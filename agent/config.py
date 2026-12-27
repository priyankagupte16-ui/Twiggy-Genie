"""Environment-driven configuration for the Twiggy Genie AI Agent."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ENV_PATH = PROJECT_ROOT / ".env"

DEFAULT_GROQ_MODEL = "openai/gpt-oss-120b"
DEFAULT_GROQ_BASE_URL = "https://api.groq.com/openai/v1"
DEFAULT_API_BASE = "http://127.0.0.1:8000"
DEFAULT_MCP_URL = "http://127.0.0.1:8001/mcp"


def _parse_float(value: str | None, default: float) -> float:
    if not value:
        return default
    try:
        parsed = float(value)
        return parsed if parsed > 0 else default
    except ValueError:
        return default


def _parse_int(value: str | None, default: int) -> int:
    if not value:
        return default
    try:
        parsed = int(value)
        return parsed if parsed > 0 else default
    except ValueError:
        return default


@dataclass(frozen=True)
class AgentConfig:
    groq_api_key: str = ""
    groq_model: str = DEFAULT_GROQ_MODEL
    groq_base_url: str = DEFAULT_GROQ_BASE_URL
    groq_timeout_seconds: float = 30.0
    api_base_url: str = DEFAULT_API_BASE
    mcp_url: str = DEFAULT_MCP_URL
    mcp_timeout_seconds: float = 30.0
    access_token: str = ""
    max_tool_iterations: int = 8

    @classmethod
    def from_env(cls, env_path: Path | str | None = DEFAULT_ENV_PATH) -> "AgentConfig":
        """Load configuration from `.env` (if present) and process environment."""
        if env_path is not None and Path(env_path).is_file():
            load_dotenv(dotenv_path=env_path, override=False)

        return cls(
            groq_api_key=os.environ.get("GROQ_API_KEY", "").strip(),
            groq_model=os.environ.get("GROQ_MODEL", DEFAULT_GROQ_MODEL).strip()
            or DEFAULT_GROQ_MODEL,
            groq_base_url=(
                os.environ.get("GROQ_BASE_URL", DEFAULT_GROQ_BASE_URL).strip()
                or DEFAULT_GROQ_BASE_URL
            ).rstrip("/"),
            groq_timeout_seconds=_parse_float(
                os.environ.get("GROQ_TIMEOUT_SECONDS"), 30.0
            ),
            api_base_url=(
                os.environ.get("TWIGGY_API_BASE", DEFAULT_API_BASE).strip()
                or DEFAULT_API_BASE
            ).rstrip("/"),
            mcp_url=os.environ.get("TWIGGY_MCP_URL", DEFAULT_MCP_URL).strip()
            or DEFAULT_MCP_URL,
            mcp_timeout_seconds=_parse_float(
                os.environ.get("TWIGGY_MCP_TIMEOUT_SECONDS"), 30.0
            ),
            access_token=os.environ.get("TWIGGY_ACCESS_TOKEN", "").strip(),
            max_tool_iterations=_parse_int(
                os.environ.get("AGENT_MAX_TOOL_ITERATIONS"), 8
            ),
        )
