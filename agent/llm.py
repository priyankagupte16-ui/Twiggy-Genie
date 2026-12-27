"""Groq API client using its OpenAI-compatible chat-completions endpoint."""

from __future__ import annotations

import json
import math
import re
import time
from dataclasses import dataclass, field
from typing import Any, Optional, Protocol

import httpx

from agent.config import DEFAULT_GROQ_BASE_URL, DEFAULT_GROQ_MODEL
from agent.errors import GroqAPIError, MissingAPIKeyError, redact_secrets


@dataclass
class LLMToolCall:
    """Normalized tool call returned by the LLM."""

    id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)
    raw_arguments: str = "{}"


@dataclass
class LLMResponse:
    """Normalized assistant completion returned by the LLM."""

    content: Optional[str] = None
    tool_calls: list[LLMToolCall] = field(default_factory=list)
    finish_reason: Optional[str] = None
    model: Optional[str] = None
    usage: Optional[dict[str, Any]] = None


class LLMClient(Protocol):
    """Minimal protocol so tests can substitute a deterministic fake LLM."""

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse: ...


def _parse_tool_arguments(raw: Any) -> tuple[dict[str, Any], str]:
    if isinstance(raw, dict):
        return raw, json.dumps(raw)
    if not raw or not isinstance(raw, str):
        return {}, "{}"
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return parsed, raw
        return {}, raw
    except json.JSONDecodeError as exc:
        raise GroqAPIError(
            f"LLM produced invalid JSON tool arguments: {exc}",
            error="invalid_tool_arguments",
            details={"raw_arguments": raw},
        ) from exc


def compact_tool_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Reduce repeated menu/search payloads sent to Groq; keep local traces intact."""
    compact = []
    user_text = next((str(m.get("content", "")).lower() for m in reversed(messages)
                      if m.get("role") == "user"), "")
    words = set(re.findall(r"[a-z]{4,}", user_text))
    for message in messages:
        if message.get("role") != "tool" or message.get("name") not in ("search_restaurants", "get_menu"):
            compact.append(message)
            continue
        try:
            data = json.loads(message.get("content", ""))
            if not isinstance(data, dict):
                raise ValueError
            field = "restaurants" if message["name"] == "search_restaurants" else "dishes"
            rows = data.get(field)
            if not isinstance(rows, list):
                raise ValueError
            if field == "restaurants":
                keys = ("id", "name", "city", "cuisine", "rating", "is_open", "price_band", "eta_minutes")
            else:
                keys = ("id", "restaurant_id", "name", "veg_type", "jain_friendly", "spice_level",
                        "allergens", "price", "prep_minutes", "rating")
                rows = sorted(rows, key=lambda d: (
                    -len(words.intersection(re.findall(r"[a-z]{4,}", str(d.get("name", "")).lower()))),
                    -float(d.get("rating") or 0)
                ))[:8]
            payload = {k: v for k, v in data.items() if k != field}
            payload[field] = [{k: row[k] for k in keys if k in row} for row in rows]
            payload["shown_count"] = len(rows)
            compact.append({**message, "content": json.dumps(payload, ensure_ascii=False)})
        except (ValueError, TypeError, AttributeError):
            compact.append(message)
    return compact


class GroqClient:
    """Async HTTP client for Groq Chat Completions with native tool calling."""

    def __init__(
        self,
        api_key: str,
        *,
        model: str = DEFAULT_GROQ_MODEL,
        base_url: str = DEFAULT_GROQ_BASE_URL,
        timeout_seconds: float = 30.0,
        temperature: float = 0.2,
        http_client: httpx.AsyncClient | None = None,
    ):
        self.api_key = (api_key or "").strip()
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.temperature = temperature
        self._http_client = http_client
        self._retry_until = 0.0

    def _rate_limit_error(self, seconds: int) -> GroqAPIError:
        return GroqAPIError(
            f"Groq rate limit reached. Try again in about {seconds} seconds.",
            error="groq_rate_limited", status_code=429,
            details={"retry_after_seconds": seconds},
        )

    def _require_key(self) -> None:
        if not self.api_key:
            raise MissingAPIKeyError()

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        self._require_key()
        remaining = math.ceil(self._retry_until - time.monotonic())
        if remaining > 0:
            raise self._rate_limit_error(remaining)

        url = f"{self.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": compact_tool_messages(messages),
            "temperature": self.temperature,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        owns_client = self._http_client is None
        client = self._http_client or httpx.AsyncClient(
            timeout=httpx.Timeout(self.timeout_seconds)
        )
        try:
            response = await client.post(url, headers=headers, json=payload)
        except httpx.TimeoutException as exc:
            raise GroqAPIError(
                f"Groq API request timed out after {self.timeout_seconds}s.",
                error="groq_timeout",
                status_code=504,
            ) from exc
        except httpx.HTTPError as exc:
            raise GroqAPIError(
                f"Failed to reach Groq API: {redact_secrets(str(exc))}",
                error="groq_network_error",
                status_code=503,
            ) from exc
        finally:
            if owns_client:
                await client.aclose()

        if response.status_code == 401:
            raise GroqAPIError(
                "Groq API rejected GROQ_API_KEY (401 Unauthorized). Check your .env file.",
                error="groq_unauthorized",
                status_code=401,
            )
        if response.status_code == 429:
            try:
                delay = float(response.headers.get("retry-after", "15"))
                if not math.isfinite(delay) or delay <= 0:
                    delay = 15
            except ValueError:
                delay = 15
            self._retry_until = time.monotonic() + delay
            raise self._rate_limit_error(math.ceil(delay))
        if response.status_code == 404:
            raise GroqAPIError(
                "Groq could not find the configured model or endpoint. Check GROQ_MODEL "
                "and GROQ_BASE_URL in your environment, then restart Streamlit.",
                error="groq_model_or_endpoint_not_found",
                status_code=404,
            )
        if response.status_code >= 400:
            detail: Any
            try:
                body = response.json()
                detail = body.get("error", body)
                msg = (
                    detail.get("message")
                    if isinstance(detail, dict)
                    else str(detail)
                )
            except Exception:
                detail = response.text
                msg = response.text
            raise GroqAPIError(
                f"Groq API error ({response.status_code}): {redact_secrets(str(msg))}",
                error="groq_api_error",
                status_code=response.status_code,
                details=redact_secrets(str(detail)) if isinstance(detail, str) else None,
            )

        try:
            data = response.json()
        except Exception as exc:
            raise GroqAPIError(
                f"Groq API returned invalid JSON: {exc}",
                error="groq_bad_response",
                status_code=502,
            ) from exc

        choices = data.get("choices") or []
        if not choices:
            raise GroqAPIError(
                "Groq API returned no completion choices.",
                error="groq_empty_response",
                status_code=502,
                details=data,
            )

        choice = choices[0]
        message = choice.get("message") or {}
        raw_calls = message.get("tool_calls") or []
        parsed_calls: list[LLMToolCall] = []
        for idx, tc in enumerate(raw_calls):
            fn = tc.get("function") or {}
            args, raw_args = _parse_tool_arguments(fn.get("arguments"))
            parsed_calls.append(
                LLMToolCall(
                    id=str(tc.get("id") or f"call_{idx}"),
                    name=str(fn.get("name") or ""),
                    arguments=args,
                    raw_arguments=raw_args,
                )
            )

        return LLMResponse(
            content=message.get("content"),
            tool_calls=parsed_calls,
            finish_reason=choice.get("finish_reason"),
            model=data.get("model", self.model),
            usage=data.get("usage"),
        )
