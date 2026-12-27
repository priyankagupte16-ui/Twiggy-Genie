"""Streamlit session-state helpers for Twiggy Genie (Stage 5)."""

from __future__ import annotations

from typing import Any, MutableMapping


def init_session_state(state: MutableMapping[str, Any]) -> None:
    """Initialize all expected session keys without overwriting existing values."""
    defaults: dict[str, Any] = {
        "auth_token": "",
        "user_id": "",
        "profile": None,
        "agent": None,
        "mcp_client": None,
        "chat_history": [],
        "cart": {"items": [], "item_count": 0, "subtotal": 0},
        "pending_preview": None,
        "orders": {},
        "active_order_id": "",
        "last_error": "",
    }
    for key, value in defaults.items():
        if key not in state:
            state[key] = value


def reset_conversation_state(state: MutableMapping[str, Any]) -> None:
    """Reset chat history and agent memory while keeping the authenticated session."""
    state["chat_history"] = []
    state["last_error"] = ""
    agent = state.get("agent")
    if agent is not None and hasattr(agent, "reset"):
        agent.reset()


def is_authenticated(state: MutableMapping[str, Any]) -> bool:
    return bool(state.get("auth_token") and state.get("profile") and state.get("mcp_client"))
