"""
Dedicated MCP Client for Twiggy Genie (Stage 4).

Connects to the Stage 3 MCP Server over Streamable HTTP at /mcp using the
official MCP Python SDK, injecting the authenticated user's Bearer token on
every HTTP request. Kept strictly separate from agent orchestration.
"""

from __future__ import annotations

import copy
import json
import time
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

import httpx
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client

from agent.errors import MCPClientError
from agent.safety import ALLOWED_TOOLS, sanitize_tool_arguments

DEFAULT_MCP_URL = "http://127.0.0.1:8001/mcp"


def _strip_access_token_from_schema(schema: dict[str, Any] | None) -> dict[str, Any]:
    """Remove `access_token` from JSON schema so auth stays out of LLM prompts."""
    if not isinstance(schema, dict):
        return {"type": "object", "properties": {}}
    cleaned = copy.deepcopy(schema)
    props = cleaned.get("properties")
    if isinstance(props, dict):
        props.pop("access_token", None)
    required = cleaned.get("required")
    if isinstance(required, list):
        cleaned["required"] = [r for r in required if r != "access_token"]
    return cleaned


def mcp_tool_to_groq_tool(tool: Any) -> dict[str, Any]:
    """Convert an MCP SDK `Tool` object into a Groq/OpenAI function-tool spec."""
    input_schema = getattr(tool, "input_schema", None)
    if input_schema is None:
        input_schema = getattr(tool, "inputSchema", None)
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description or "",
            "parameters": _strip_access_token_from_schema(input_schema),
        },
    }


def _extract_structured_result(call_result: Any) -> dict[str, Any]:
    """Extract a structured dict from an MCP CallToolResult."""
    structured = getattr(call_result, "structured_content", None)
    if isinstance(structured, dict):
        return dict(structured)

    content = getattr(call_result, "content", None) or []
    for block in content:
        text = getattr(block, "text", None)
        if text:
            try:
                parsed = json.loads(text)
                if isinstance(parsed, dict):
                    return parsed
                return {"ok": not bool(getattr(call_result, "is_error", False)), "data": parsed}
            except json.JSONDecodeError:
                return {
                    "ok": not bool(getattr(call_result, "is_error", False)),
                    "message": text,
                }

    return {
        "ok": not bool(getattr(call_result, "is_error", False)),
        "message": "Empty tool response.",
    }


class TwiggyMCPSession:
    """Active MCP ClientSession scoped to a single async context / turn."""

    def __init__(self, session: ClientSession, *, allowed_tools: frozenset[str]):
        self._session = session
        self._allowed_tools = allowed_tools

    async def list_tools(self) -> list[Any]:
        """List MCP tools filtered to the allowed toolset."""
        try:
            listed = await self._session.list_tools()
        except Exception as exc:
            raise MCPClientError(
                f"Failed to list MCP tools: {exc}",
                error="mcp_list_tools_failed",
            ) from exc
        return [t for t in listed.tools if t.name in self._allowed_tools]

    async def list_groq_tools(self) -> list[dict[str, Any]]:
        """Return Groq/OpenAI-compatible tool definitions for allowed MCP tools."""
        tools = await self.list_tools()
        return [mcp_tool_to_groq_tool(t) for t in tools]

    async def call_tool(
        self, name: str, arguments: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any], float]:
        """
        Invoke an allowed MCP tool.

        Returns `(result_dict, duration_ms)`.
        """
        if name not in self._allowed_tools:
            return (
                {
                    "ok": False,
                    "error": "tool_not_allowed",
                    "message": f"Tool '{name}' is not in the allowed MCP toolset.",
                },
                0.0,
            )

        clean_args = sanitize_tool_arguments(arguments or {})
        start = time.perf_counter()
        try:
            raw_result = await self._session.call_tool(name, clean_args)
        except httpx.TimeoutException as exc:
            elapsed = (time.perf_counter() - start) * 1000.0
            raise MCPClientError(
                f"MCP tool '{name}' timed out: {exc}",
                error="mcp_timeout",
                status_code=504,
            ) from exc
        except Exception as exc:
            elapsed = (time.perf_counter() - start) * 1000.0
            raise MCPClientError(
                f"MCP tool '{name}' call failed: {exc}",
                error="mcp_call_failed",
                details={"tool": name, "duration_ms": round(elapsed, 1)},
            ) from exc

        elapsed = (time.perf_counter() - start) * 1000.0
        return _extract_structured_result(raw_result), elapsed


class TwiggyMCPClient:
    """
    Streamable HTTP MCP client using the official MCP Python SDK.

    Every request to `/mcp` carries `Authorization: Bearer <access_token>`.
    """

    def __init__(
        self,
        mcp_url: str = DEFAULT_MCP_URL,
        access_token: str = "",
        *,
        timeout_seconds: float = 30.0,
        allowed_tools: frozenset[str] = ALLOWED_TOOLS,
    ):
        self.mcp_url = mcp_url
        self._access_token = (access_token or "").strip()
        self.timeout_seconds = timeout_seconds
        self.allowed_tools = allowed_tools

    def set_access_token(self, token: str) -> None:
        self._access_token = (token or "").strip()

    def _auth_headers(self) -> dict[str, str]:
        if not self._access_token:
            return {}
        return {"Authorization": f"Bearer {self._access_token}"}

    @asynccontextmanager
    async def session(self) -> AsyncIterator[TwiggyMCPSession]:
        """Open a Streamable HTTP MCP session with the user's Bearer token."""
        headers = self._auth_headers()
        timeout = httpx.Timeout(self.timeout_seconds)
        yielded = False
        try:
            async with httpx.AsyncClient(headers=headers, timeout=timeout) as http_client:
                async with streamable_http_client(
                    self.mcp_url, http_client=http_client
                ) as (read_stream, write_stream):
                    async with ClientSession(read_stream, write_stream) as mcp_session:
                        await mcp_session.initialize()
                        yielded = True
                        yield TwiggyMCPSession(
                            mcp_session, allowed_tools=self.allowed_tools
                        )
        except MCPClientError:
            raise
        except httpx.TimeoutException as exc:
            if yielded:
                raise
            raise MCPClientError(
                f"Timed out connecting to MCP server at {self.mcp_url}: {exc}",
                error="mcp_timeout",
                status_code=504,
            ) from exc
        except Exception as exc:
            if yielded:
                # Unwrap anyio TaskGroup ExceptionGroup around caller exceptions.
                if isinstance(exc, BaseExceptionGroup) and len(exc.exceptions) == 1:
                    inner = exc.exceptions[0]
                    while isinstance(inner, BaseExceptionGroup) and len(inner.exceptions) == 1:
                        inner = inner.exceptions[0]
                    raise inner from exc
                raise
            raise MCPClientError(
                f"Failed to connect to MCP server at {self.mcp_url}: {exc}",
                error="mcp_connection_failed",
                status_code=503,
            ) from exc

    async def list_tools(self) -> list[Any]:
        async with self.session() as active:
            return await active.list_tools()

    async def list_groq_tools(self) -> list[dict[str, Any]]:
        async with self.session() as active:
            return await active.list_groq_tools()

    async def call_tool(
        self, name: str, arguments: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any], float]:
        async with self.session() as active:
            return await active.call_tool(name, arguments)
