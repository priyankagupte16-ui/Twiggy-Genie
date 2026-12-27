"""Bearer-token extraction for MCP tool calls."""

from __future__ import annotations

from typing import Optional

from mcp.server.mcpserver.context import Context


class AuthError(Exception):
    def __init__(self, message: str, error: str = "unauthorized"):
        super().__init__(message)
        self.error = error
        self.message = message


def bearer_from_header(authorization: Optional[str]) -> Optional[str]:
    if not authorization:
        return None
    parts = authorization.split()
    if len(parts) == 2 and parts[0].lower() == "bearer" and parts[1].strip():
        return parts[1].strip()
    return None


def resolve_access_token(
    access_token: Optional[str] = None,
    ctx: Optional[Context] = None,
) -> str:
    """
    Resolve the user's bearer token.

    Preference order:
      1. Explicit tool argument `access_token`
      2. HTTP Authorization: Bearer <token> from the MCP request
    """
    if access_token and access_token.strip():
        return access_token.strip()

    if ctx is not None:
        try:
            headers = ctx.headers or {}
        except (ValueError, LookupError, AttributeError):
            headers = {}
        # Starlette headers are case-insensitive Mapping
        auth = None
        for key, value in headers.items():
            if key.lower() == "authorization":
                auth = value
                break
        token = bearer_from_header(auth)
        if token:
            return token

    raise AuthError(
        "Bearer token required. Pass access_token to the tool or set "
        "Authorization: Bearer <token> on the MCP HTTP request."
    )
