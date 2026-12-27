"""Regression tests for the Stage 6 safety controls."""

from contextlib import asynccontextmanager

import pytest

from agent.llm import LLMResponse, LLMToolCall
from agent.orchestrator import TwiggyAgent
from agent.safety import is_explicit_high_value_confirmation, sanitize_tool_arguments
from agent.schemas import ConfirmationState, UserProfile
from tests.conftest import auth_headers, create_token


def test_credentials_are_removed_recursively():
    assert sanitize_tool_arguments({"nested": [{"Authorization": "secret", "value": "Bearer abc123"}],
                                    "password": "secret"}) == {"nested": [{"value": "Bearer [REDACTED]"}]}


def test_high_value_requires_specific_acknowledgment():
    assert not is_explicit_high_value_confirmation("Yes, place it", 2500)
    assert not is_explicit_high_value_confirmation("Yes, confirm 12500", 2500)
    assert is_explicit_high_value_confirmation("Yes, confirm the Rs 2500 order", 2500)
    state = ConfirmationState()
    state.record_preview({"confirmation_id": "x", "total": 2500}, 1)
    assert state.requires_high_value_confirm


@pytest.mark.parametrize("flag", ["true", "false", 1, 0])
def test_api_rejects_coerced_confirmation(client, flag):
    token = create_token(client)["access_token"]
    response = client.post("/api/orders", headers=auth_headers(token),
                           json={"confirmation_id": "x", "high_value_confirmed": flag})
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_preview_is_rendered_from_tool_data_even_if_model_omits_it():
    class Session:
        async def list_groq_tools(self):
            return []

        async def call_tool(self, name, arguments):
            return {"ok": True, "confirmation_id": "c", "total": 343,
                    "delivery_eta_minutes": 25, "items": [{"name": "Idli", "quantity": 1, "line_total": 343}]}, 1

    class MCP:
        @asynccontextmanager
        async def session(self):
            yield Session()

    class LLM:
        def __init__(self):
            self.calls = 0

        async def chat(self, messages, tools=None):
            self.calls += 1
            if self.calls == 1:
                return LLMResponse(tool_calls=[LLMToolCall("1", "preview_order")])
            return LLMResponse(content="Everything is ready.")

    turn = await TwiggyAgent(llm=LLM(), mcp_client=MCP(), profile=UserProfile()).handle_message("Preview")
    assert all(value in turn.reply for value in ("Idli", "343", "25", "Confirmation ID: c", "confirm"))


@pytest.mark.asyncio
@pytest.mark.parametrize("max_steps", [1, 2])
async def test_preview_is_displayed_or_cleared_if_turn_cannot_finish(max_steps):
    class Session:
        async def list_groq_tools(self):
            return []

        async def call_tool(self, name, arguments):
            return {"ok": True, "confirmation_id": "c", "total": 343,
                    "delivery_eta_minutes": 25, "items": [{"name": "Idli", "quantity": 1, "line_total": 343}]}, 1

    class MCP:
        @asynccontextmanager
        async def session(self):
            yield Session()

    class LLM:
        def __init__(self):
            self.calls = 0

        async def chat(self, messages, tools=None):
            self.calls += 1
            if self.calls == 1:
                return LLMResponse(tool_calls=[LLMToolCall("1", "preview_order")])
            raise RuntimeError("provider unavailable")

    agent = TwiggyAgent(llm=LLM(), mcp_client=MCP(), profile=UserProfile(), max_tool_iterations=max_steps)
    turn = await agent.handle_message("Preview")
    if max_steps == 1:
        assert "Confirmation ID: c" in turn.reply
    else:
        assert agent.confirmation.confirmation_id is None
        assert turn.pending_confirmation is None
