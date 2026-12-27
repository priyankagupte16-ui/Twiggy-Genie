"""Code-level safety guards for tool calling and order confirmation."""

from __future__ import annotations

import re
from typing import Any, Optional

from agent.schemas import ConfirmationState
from agent.errors import redact_secrets

ALLOWED_TOOLS: frozenset[str] = frozenset(
    {
        "search_restaurants",
        "get_menu",
        "add_to_cart",
        "view_cart",
        "preview_order",
        "place_order",
        "track_order",
        "cancel_order",
    }
)

# Negative phrases take priority over affirmative ones.
_NEGATION_RE = re.compile(
    r"\b(no|nope|nah|don't|do not|dont|cancel|stop|wait|hold on|not yet|"
    r"never mind|nevermind|change|modify|instead|remove|skip|abort|decline)\b",
    re.IGNORECASE,
)

# Explicit affirmative intent to place an order.
_CONFIRM_RE = re.compile(
    r"\b(yes|yeah|yep|yup|confirm|confirmed|go ahead|proceed|place it|"
    r"place the order|place my order|place order|order it|approve|approved|"
    r"sounds good|do it|please place|submit order)\b",
    re.IGNORECASE,
)

# Stronger explicit intent mentioning high-value / total / amount for > Rs 2000 orders.
_HIGH_VALUE_RE = re.compile(
    r"\b(yes|confirm|confirmed|approve|approved|proceed|go ahead|place|"
    r"accept|aware|understand|okay|ok)\b",
    re.IGNORECASE,
)


_QUESTION_PREFIX_RE = re.compile(
    r"^\s*(can|could|would|should|is|are|do|does|did|what|which|when|where|why|how)\b",
    re.IGNORECASE,
)


def is_explicit_confirmation(user_message: str) -> bool:
    """Return True only if the user explicitly confirms and does not negate or ask a question."""
    text = (user_message or "").strip()
    if not text:
        return False
    if "?" in text or _QUESTION_PREFIX_RE.search(text):
        return False
    if _NEGATION_RE.search(text):
        return False
    return bool(_CONFIRM_RE.search(text))


def is_explicit_high_value_confirmation(
    user_message: str, total: Optional[int] = None
) -> bool:
    """
    For orders exceeding Rs 2000, require an unambiguous confirmation message
    in a turn *after* the user has seen the high-value warning.
    """
    text = (user_message or "").strip()
    if not text or "?" in text or _QUESTION_PREFIX_RE.search(text) or _NEGATION_RE.search(text):
        return False
    if not _CONFIRM_RE.search(text):
        return False
    # A generic yes does not acknowledge the high-value warning.
    if total is not None and re.search(rf"(?<!\d){total}(?!\d)", text):
        return True
    return bool(re.search(r"\b(high[ -]value|above (?:rs\.?\s*)?2000|over (?:rs\.?\s*)?2000)\b", text, re.I))


def sanitize_tool_arguments(arguments: dict[str, Any]) -> dict[str, Any]:
    """Remove credentials at every depth before storing or forwarding arguments."""
    def clean(value: Any) -> Any:
        if isinstance(value, dict):
            return {k: clean(v) for k, v in value.items()
                    if str(k).lower() not in {"access_token", "authorization", "api_key", "password"}}
        if isinstance(value, list):
            return [clean(v) for v in value]
        if isinstance(value, str):
            return redact_secrets(value)
        return value
    return clean(arguments)


def validate_tool_call(
    tool_name: str,
    arguments: dict[str, Any],
    *,
    confirmation: ConfirmationState,
    current_turn: int,
    latest_user_message: str,
) -> Optional[dict[str, Any]]:
    """
    Validate a proposed tool call before executing it against MCP.

    Returns None if allowed, or a structured error dict explaining why it was blocked.
    """
    if tool_name not in ALLOWED_TOOLS:
        return {
            "ok": False,
            "error": "tool_not_allowed",
            "message": (
                f"Tool '{tool_name}' is not available. "
                f"Allowed tools: {sorted(ALLOWED_TOOLS)}."
            ),
        }

    if tool_name != "place_order":
        return None

    # Rule 1: Must have an active preview_order confirmation_id.
    if not confirmation.confirmation_id or confirmation.preview_shown_turn is None:
        return {
            "ok": False,
            "error": "confirmation_required",
            "message": (
                "Cannot call place_order before calling preview_order and showing "
                "the complete order preview to the user for explicit confirmation."
            ),
        }

    # Rule 2: Must use the exact confirmation_id from the latest preview.
    requested_id = str(arguments.get("confirmation_id") or "").strip()
    if not requested_id or requested_id != confirmation.confirmation_id:
        return {
            "ok": False,
            "error": "confirmation_mismatch",
            "message": (
                "Provided confirmation_id does not match the latest preview_order "
                "result. Show the current preview and ask the user to confirm."
            ),
        }

    # Rule 3: Cannot preview and place in the same turn — user must see preview first.
    if confirmation.preview_shown_turn >= current_turn:
        return {
            "ok": False,
            "error": "awaiting_user_confirmation",
            "message": (
                "Order preview was just generated in this turn. Present the full "
                "preview (items, total, ETA, and any high-value warning) and wait "
                "for the user's explicit confirmation in their next message before "
                "calling place_order."
            ),
        }

    # Rule 4: User's latest message must explicitly confirm placing the order.
    if not is_explicit_confirmation(latest_user_message):
        return {
            "ok": False,
            "error": "explicit_confirmation_missing",
            "message": (
                "The user has not explicitly confirmed placing this order. "
                "Ask the user to confirm clearly (e.g. 'Yes, place the order')."
            ),
        }

    # Rule 5: High-value orders (> Rs 2000) require high_value_confirmed=true
    # AND explicit high-value confirmation from the user.
    if confirmation.requires_high_value_confirm:
        if arguments.get("high_value_confirmed") is not True:
            return {
                "ok": False,
                "error": "high_value_confirmation_required",
                "message": (
                    f"Order total Rs {confirmation.total} exceeds "
                    f"Rs {confirmation.high_value_threshold}. Confirm explicitly "
                    "with the user and call place_order with high_value_confirmed=true."
                ),
            }
        if not is_explicit_high_value_confirmation(
            latest_user_message, confirmation.total
        ):
            return {
                "ok": False,
                "error": "high_value_confirmation_required",
                "message": (
                    f"Order total Rs {confirmation.total} exceeds "
                    f"Rs {confirmation.high_value_threshold}. Wait for explicit "
                    "user confirmation of this high-value order."
                ),
            }

    return None
