"""
Multi-turn Twiggy Genie AI Agent orchestrator (Stage 4).

Coordinates the Groq LLM client, the separate Streamable HTTP MCP client,
conversation history, structured tool-call tracing, and code-level safety guards.
"""

from __future__ import annotations

import json
from typing import Any, Protocol

from agent.errors import (
    AgentError,
    GroqAPIError,
    MCPClientError,
    MissingAPIKeyError,
    redact_secrets,
)
from agent.llm import LLMClient
from agent.prompts import build_system_prompt
from agent.safety import sanitize_tool_arguments, validate_tool_call
from agent.schemas import (
    AgentTurnResult,
    ConfirmationState,
    ToolCallRecord,
    UserProfile,
)


class MCPSessionLike(Protocol):
    async def list_groq_tools(self) -> list[dict[str, Any]]: ...
    async def call_tool(
        self, name: str, arguments: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any], float]: ...


class MCPClientLike(Protocol):
    def session(self) -> Any: ...


def _render_preview(state: ConfirmationState) -> str:
    lines = ["Order preview"]
    for item in state.items:
        name = item.get("name") or item.get("dish_id", "Dish")
        unit = f" at Rs {item['unit_price']} each" if "unit_price" in item else ""
        lines.append(f"- {name} × {item.get('quantity', 1)}{unit} — Rs {item.get('line_total', '-')}")
    lines.extend([f"Total: Rs {state.total}", f"Delivery ETA: {state.delivery_eta_minutes} minutes",
                  f"Confirmation ID: {state.confirmation_id}"])
    if state.requires_high_value_confirm:
        lines.append(f"This exceeds Rs {state.high_value_threshold}. Please explicitly confirm this high-value order.")
    else:
        lines.append("Please confirm if you want to place this order.")
    return "\n".join(lines)


class TwiggyAgent:
    """Stateful multi-turn agent with a bounded, safety-guarded tool-calling loop."""

    def __init__(
        self,
        *,
        llm: LLMClient,
        mcp_client: MCPClientLike,
        profile: UserProfile,
        max_tool_iterations: int = 8,
    ):
        self.llm = llm
        self.mcp_client = mcp_client
        self.profile = profile
        self.max_tool_iterations = max(1, max_tool_iterations)

        self.system_prompt = build_system_prompt(profile)
        self.messages: list[dict[str, Any]] = [
            {"role": "system", "content": self.system_prompt}
        ]
        self.confirmation = ConfirmationState()
        self.turn_number = 0

    def reset(self) -> None:
        """Clear conversation history and pending confirmation state."""
        self.messages = [{"role": "system", "content": self.system_prompt}]
        self.confirmation.clear()
        self.turn_number = 0

    def _update_confirmation_state(
        self, tool_name: str, result: dict[str, Any]
    ) -> None:
        if not result.get("ok"):
            # If the backend rejects a confirmation as expired/invalid, clear stale state.
            if tool_name == "place_order" and result.get("error") in (
                "confirmation_expired",
                "invalid_confirmation",
                "stale_confirmation",
            ):
                self.confirmation.clear()
            return

        if tool_name == "preview_order":
            self.confirmation.record_preview(result, turn=self.turn_number)
        elif tool_name == "add_to_cart":
            # Any cart mutation invalidates a prior preview confirmation.
            self.confirmation.clear()
        elif tool_name == "place_order":
            # Confirmation is single-use.
            self.confirmation.clear()

    async def handle_message(self, user_message: str) -> AgentTurnResult:
        """Process one user turn through the safe MCP tool-calling loop."""
        user_text = (user_message or "").strip()
        if not user_text:
            return AgentTurnResult(
                reply="Please tell me what you would like to order or check.",
                pending_confirmation=self.confirmation.summary(),
            )

        prev_len = len(self.messages)
        prev_turn = self.turn_number
        self.turn_number += 1
        self.messages.append({"role": "user", "content": redact_secrets(user_text)})
        turn_records: list[ToolCallRecord] = []
        iterations = 0

        try:
            async with self.mcp_client.session() as mcp_session:
                tools = await mcp_session.list_groq_tools()

                for _ in range(self.max_tool_iterations):
                    iterations += 1
                    response = await self.llm.chat(self.messages, tools=tools)

                    if not response.tool_calls:
                        reply = (response.content or "").strip() or (
                            "I'm not sure how to help with that. Could you clarify?"
                        )
                        if self.confirmation.confirmation_id and self.confirmation.preview_shown_turn == self.turn_number:
                            reply = _render_preview(self.confirmation)
                        reply = redact_secrets(reply)
                        self.messages.append({"role": "assistant", "content": reply})
                        return AgentTurnResult(
                            reply=reply,
                            tool_calls=turn_records,
                            pending_confirmation=self.confirmation.summary(),
                            iterations=iterations,
                        )

                    # Record sanitized assistant tool-call message (never persist access_token).
                    self.messages.append(
                        {
                            "role": "assistant",
                            "content": response.content,
                            "tool_calls": [
                                {
                                    "id": tc.id,
                                    "type": "function",
                                    "function": {
                                        "name": tc.name,
                                        "arguments": json.dumps(
                                            sanitize_tool_arguments(tc.arguments),
                                            ensure_ascii=False,
                                        ),
                                    },
                                }
                                for tc in response.tool_calls
                            ],
                        }
                    )

                    # Execute each proposed tool call through safety checks.
                    for tc in response.tool_calls:
                        clean_args = sanitize_tool_arguments(tc.arguments)
                        blocked_reason = validate_tool_call(
                            tc.name,
                            clean_args,
                            confirmation=self.confirmation,
                            current_turn=self.turn_number,
                            latest_user_message=user_text,
                        )

                        if blocked_reason is not None:
                            record = ToolCallRecord(
                                name=tc.name,
                                arguments=clean_args,
                                result=blocked_reason,
                                ok=False,
                                error=str(blocked_reason.get("error") or "blocked"),
                                blocked=True,
                                duration_ms=0.0,
                            )
                            result_payload = blocked_reason
                        else:
                            result_payload, duration_ms = await mcp_session.call_tool(
                                tc.name, clean_args
                            )
                            result_payload = sanitize_tool_arguments(result_payload)
                            ok = bool(result_payload.get("ok", True))
                            record = ToolCallRecord(
                                name=tc.name,
                                arguments=clean_args,
                                result=result_payload,
                                ok=ok,
                                error=(
                                    None
                                    if ok
                                    else str(result_payload.get("error") or "tool_error")
                                ),
                                blocked=False,
                                duration_ms=duration_ms,
                            )
                            self._update_confirmation_state(tc.name, result_payload)

                        turn_records.append(record)
                        self.messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": tc.id,
                                "name": tc.name,
                                "content": json.dumps(result_payload, ensure_ascii=False),
                            }
                        )

                # Safety stop if max_tool_iterations is reached.
                reply = (
                    "I stopped after reaching the maximum number of tool steps "
                    "for this turn to keep things safe. Could you please clarify "
                    "or rephrase your request?"
                )
                if self.confirmation.confirmation_id and self.confirmation.preview_shown_turn == self.turn_number:
                    reply = _render_preview(self.confirmation)
                self.messages.append({"role": "assistant", "content": reply})
                return AgentTurnResult(
                    reply=reply,
                    tool_calls=turn_records,
                    error=reply,
                    error_code="max_tool_iterations_reached",
                    pending_confirmation=self.confirmation.summary(),
                    iterations=iterations,
                )

        except MissingAPIKeyError as exc:
            if self.confirmation.preview_shown_turn == self.turn_number:
                self.confirmation.clear()
            self.messages = self.messages[:prev_len]
            self.turn_number = prev_turn
            return AgentTurnResult(
                reply=exc.message,
                tool_calls=turn_records,
                error=exc.message,
                error_code=exc.error,
                pending_confirmation=self.confirmation.summary(),
                iterations=iterations,
            )
        except GroqAPIError as exc:
            if exc.error == "groq_rate_limited" and any(r.ok and not r.blocked for r in turn_records):
                completed = [r for r in turn_records if r.ok and not r.blocked]
                placed = next((r for r in reversed(completed) if r.name == "place_order"), None)
                if placed:
                    reply = f"Order placed. Order ID: {placed.result.get('id', 'see order panel')}."
                elif self.confirmation.confirmation_id and self.confirmation.preview_shown_turn == self.turn_number:
                    reply = _render_preview(self.confirmation)
                elif any(r.name == "add_to_cart" for r in completed):
                    reply = "Your cart was updated. Review the cart before confirming an order."
                else:
                    reply = ("Your search results are ready below. Choose a dish to add it to your cart, "
                             "then review the order for approval.")
                reply += f" {exc.message}"
                self.messages.append({"role": "assistant", "content": reply})
                return AgentTurnResult(reply=reply, tool_calls=turn_records,
                                       pending_confirmation=self.confirmation.summary(),
                                       error_code=exc.error, iterations=iterations)
            if self.confirmation.preview_shown_turn == self.turn_number:
                self.confirmation.clear()
            self.messages = self.messages[:prev_len]
            self.turn_number = prev_turn
            safe_msg = redact_secrets(exc.message)
            return AgentTurnResult(reply=safe_msg, tool_calls=turn_records, error=safe_msg,
                                   error_code=exc.error, pending_confirmation=self.confirmation.summary(),
                                   iterations=iterations)
        except (MCPClientError, AgentError) as exc:
            if self.confirmation.preview_shown_turn == self.turn_number:
                self.confirmation.clear()
            self.messages = self.messages[:prev_len]
            self.turn_number = prev_turn
            safe_msg = redact_secrets(exc.message)
            return AgentTurnResult(
                reply=f"Sorry, I encountered an error: {safe_msg}",
                tool_calls=turn_records,
                error=safe_msg,
                error_code=exc.error,
                pending_confirmation=self.confirmation.summary(),
                iterations=iterations,
            )
        except Exception:
            if self.confirmation.preview_shown_turn == self.turn_number:
                self.confirmation.clear()
            self.messages = self.messages[:prev_len]
            self.turn_number = prev_turn
            safe_msg = "An unexpected internal error occurred. Please try again."
            return AgentTurnResult(
                reply=f"Sorry, {safe_msg}",
                tool_calls=turn_records,
                error=safe_msg,
                error_code="unexpected_error",
                pending_confirmation=self.confirmation.summary(),
                iterations=iterations,
            )
