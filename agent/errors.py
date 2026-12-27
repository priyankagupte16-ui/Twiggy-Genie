"""Structured error types for the Twiggy Genie AI Agent."""

from __future__ import annotations

import re
from typing import Any

_SECRET_PATTERNS = (
    re.compile(r"(Bearer\s+)[A-Za-z0-9._\-~+/=]+", re.IGNORECASE),
    re.compile(r"\bgsk_[A-Za-z0-9_\-]{8,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}\b"),
)


def redact_secrets(text: str) -> str:
    """Redact bearer tokens and API keys from error messages before display."""
    cleaned = str(text or "")
    cleaned = _SECRET_PATTERNS[0].sub(r"\1[REDACTED]", cleaned)
    cleaned = _SECRET_PATTERNS[1].sub("[REDACTED_GROQ_KEY]", cleaned)
    cleaned = _SECRET_PATTERNS[2].sub("[REDACTED_API_KEY]", cleaned)
    return cleaned


class AgentError(Exception):
    """Base error raised by agent components."""

    def __init__(
        self,
        message: str,
        *,
        error: str = "agent_error",
        status_code: int | None = None,
        details: Any = None,
    ):
        super().__init__(message)
        self.message = message
        self.error = error
        self.status_code = status_code
        self.details = details

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "ok": False,
            "error": self.error,
            "message": self.message,
        }
        if self.status_code is not None:
            payload["status_code"] = self.status_code
        if self.details is not None:
            payload["details"] = self.details
        return payload


class MissingAPIKeyError(AgentError):
    """Raised when GROQ_API_KEY is not configured."""

    def __init__(
        self,
        message: str = (
            "GROQ_API_KEY is missing. Set GROQ_API_KEY in your .env file "
            "or environment before running the agent."
        ),
    ):
        super().__init__(message, error="missing_api_key", status_code=401)


class GroqAPIError(AgentError):
    """Raised when the Groq chat-completions API fails or times out."""

    def __init__(
        self,
        message: str,
        *,
        error: str = "groq_api_error",
        status_code: int | None = None,
        details: Any = None,
    ):
        super().__init__(
            message, error=error, status_code=status_code, details=details
        )


class MCPClientError(AgentError):
    """Raised when connecting to or calling the MCP server fails."""

    def __init__(
        self,
        message: str,
        *,
        error: str = "mcp_error",
        status_code: int | None = None,
        details: Any = None,
    ):
        super().__init__(
            message, error=error, status_code=status_code, details=details
        )
