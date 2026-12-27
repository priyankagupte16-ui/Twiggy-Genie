"""
Stage 4 AI Agent tests.

Covers:
- GroqClient (missing key, HTTP 401/429/500, timeouts, tool-call parsing)
- TwiggyMCPClient schema stripping (no access_token leaked to LLM) & allowlist
- Tool selection & multi-turn ordering across all 8 MCP tools
- Clarification questions (ambiguous request, no hallucinated tool calls)
- Confirmation gate (no preview, same-turn preview+place, non-confirmation, negation,
  high-value > Rs 2000 confirmation, cart mutation invalidates confirmation)
- Removal limitation honesty (disallowed tool `remove_from_cart` blocked)
- Bounded tool-calling loop (max_tool_iterations)
- Backend error propagation & prompt-injection resilience
- Real Streamable HTTP /mcp integration with Stage 2 + Stage 3 servers (live TCP)
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from collections import deque
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest

from agent.config import AgentConfig
from agent.errors import GroqAPIError, MCPClientError, MissingAPIKeyError
from agent.llm import GroqClient, LLMResponse, LLMToolCall
from agent.mcp_client import TwiggyMCPClient, mcp_tool_to_groq_tool
from agent.orchestrator import TwiggyAgent
from agent.safety import (
    ALLOWED_TOOLS,
    is_explicit_confirmation,
    is_explicit_high_value_confirmation,
    sanitize_tool_arguments,
    validate_tool_call,
)
from agent.schemas import ConfirmationState, UserProfile
from app.main import app as fastapi_app
from mcp_server.commerce_client import CommerceClient, set_commerce_client
from mcp_server.server import mcp as mcp_server


class FakeLLM:
    """Scripted LLM returning predetermined LLMResponse objects in order."""

    def __init__(self, script: list[LLMResponse | Exception]):
        self._script = deque(script)
        self.calls: list[dict[str, Any]] = []

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        self.calls.append(
            {
                "messages": list(messages),
                "tools": tools,
            }
        )
        if not self._script:
            raise AssertionError("FakeLLM script exhausted unexpectedly.")
        nxt = self._script.popleft()
        if isinstance(nxt, Exception):
            raise nxt
        return nxt


class FakeMCPSession:
    def __init__(self, handlers: dict[str, Any]):
        self._handlers = handlers
        self.invoked: list[tuple[str, dict[str, Any]]] = []

    async def list_groq_tools(self) -> list[dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": f"Tool {name}",
                    "parameters": {"type": "object", "properties": {}},
                },
            }
            for name in sorted(ALLOWED_TOOLS)
        ]

    async def call_tool(
        self, name: str, arguments: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any], float]:
        args = dict(arguments or {})
        self.invoked.append((name, args))
        handler = self._handlers.get(name)
        if handler is None:
            return {"ok": False, "error": "unhandled_tool", "message": name}, 1.0
        result = handler(args) if callable(handler) else handler
        return result, 1.5


class FakeMCPClient:
    def __init__(self, handlers: dict[str, Any], *, fail_connect: Exception | None = None):
        self.session_obj = FakeMCPSession(handlers)
        self._fail_connect = fail_connect

    @asynccontextmanager
    async def session(self):
        if self._fail_connect is not None:
            raise self._fail_connect
        yield self.session_obj


# ---------------------------------------------------------------------------
# GroqClient & config tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_groq_missing_api_key_raises():
    client = GroqClient(api_key="")
    with pytest.raises(MissingAPIKeyError):
        await client.chat([{"role": "user", "content": "hi"}])


@pytest.mark.asyncio
async def test_groq_parses_tool_calls_and_sends_auth_header():
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers.get("Authorization")
        seen["body"] = json.loads(request.content.decode())
        return httpx.Response(
            200,
            json={
                "model": "openai/gpt-oss-120b",
                "choices": [
                    {
                        "finish_reason": "tool_calls",
                        "message": {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "call_1",
                                    "type": "function",
                                    "function": {
                                        "name": "search_restaurants",
                                        "arguments": json.dumps({"city": "Pune", "veg": True}),
                                    },
                                }
                            ],
                        },
                    }
                ],
                "usage": {"total_tokens": 42},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = GroqClient(api_key="test-key-123", http_client=http)
        resp = await client.chat(
            [{"role": "user", "content": "Find veg restaurants in Pune"}],
            tools=[{"type": "function", "function": {"name": "search_restaurants", "parameters": {}}}],
        )

    assert seen["auth"] == "Bearer test-key-123"
    assert seen["body"]["model"] == "openai/gpt-oss-120b"
    assert seen["body"]["tool_choice"] == "auto"
    assert len(resp.tool_calls) == 1
    assert resp.tool_calls[0].name == "search_restaurants"
    assert resp.tool_calls[0].arguments == {"city": "Pune", "veg": True}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status_code,expected_error",
    [(401, "groq_unauthorized"), (404, "groq_model_or_endpoint_not_found"),
     (429, "groq_rate_limited"), (500, "groq_api_error")],
)
async def test_groq_http_errors(status_code: int, expected_error: str):
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code, json={"error": {"message": "boom"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = GroqClient(api_key="test-key", http_client=http)
        with pytest.raises(GroqAPIError) as exc_info:
            await client.chat([{"role": "user", "content": "hi"}])

    assert exc_info.value.error == expected_error
    assert exc_info.value.status_code == status_code


@pytest.mark.asyncio
async def test_groq_timeout():
    def handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = GroqClient(api_key="test-key", timeout_seconds=1.0, http_client=http)
        with pytest.raises(GroqAPIError) as exc_info:
            await client.chat([{"role": "user", "content": "hi"}])

    assert exc_info.value.error == "groq_timeout"
    assert exc_info.value.status_code == 504


def test_config_loads_from_env_file(tmp_path, monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_MODEL", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text("GROQ_API_KEY=from-dotenv\nGROQ_MODEL=openai/gpt-oss-20b\n")
    cfg = AgentConfig.from_env(env_path=env_file)
    assert cfg.groq_api_key == "from-dotenv"
    assert cfg.groq_model == "openai/gpt-oss-20b"


# ---------------------------------------------------------------------------
# Schema stripping & safety guards
# ---------------------------------------------------------------------------


def test_mcp_tool_conversion_strips_access_token():
    class DummyTool:
        name = "add_to_cart"
        description = "Add dish"
        input_schema = {
            "type": "object",
            "properties": {
                "access_token": {"type": "string"},
                "dish_id": {"type": "string"},
                "quantity": {"type": "integer"},
            },
            "required": ["access_token", "dish_id"],
        }

    spec = mcp_tool_to_groq_tool(DummyTool())
    params = spec["function"]["parameters"]
    assert "access_token" not in params["properties"]
    assert "access_token" not in params["required"]
    assert "dish_id" in params["properties"]
    assert sanitize_tool_arguments({"access_token": "evil", "dish_id": "D0001"}) == {
        "dish_id": "D0001"
    }


def test_confirmation_helpers():
    assert is_explicit_confirmation("Yes, please place the order") is True
    assert is_explicit_confirmation("confirm") is True
    assert is_explicit_confirmation("Go ahead") is True
    assert is_explicit_confirmation("No, wait, cancel that") is False
    assert is_explicit_confirmation("Don't place it yet") is False
    assert is_explicit_confirmation("What is the ETA?") is False
    assert is_explicit_high_value_confirmation("Yes, confirm Rs 2058", 2058) is True
    assert is_explicit_high_value_confirmation("No, too expensive", 2058) is False


def test_validate_tool_call_blocks_unsafe_place_order():
    state = ConfirmationState()
    # No preview yet
    err = validate_tool_call(
        "place_order",
        {"confirmation_id": "c1"},
        confirmation=state,
        current_turn=1,
        latest_user_message="yes",
    )
    assert err["error"] == "confirmation_required"

    # Same-turn preview -> blocked
    state.record_preview({"confirmation_id": "c1", "total": 343, "requires_high_value_confirm": False}, turn=1)
    err = validate_tool_call(
        "place_order",
        {"confirmation_id": "c1"},
        confirmation=state,
        current_turn=1,
        latest_user_message="yes",
    )
    assert err["error"] == "awaiting_user_confirmation"

    # Next turn, ambiguous message -> blocked
    err = validate_tool_call(
        "place_order",
        {"confirmation_id": "c1"},
        confirmation=state,
        current_turn=2,
        latest_user_message="looks interesting",
    )
    assert err["error"] == "explicit_confirmation_missing"

    # Next turn, wrong confirmation_id -> blocked
    err = validate_tool_call(
        "place_order",
        {"confirmation_id": "wrong"},
        confirmation=state,
        current_turn=2,
        latest_user_message="yes, place it",
    )
    assert err["error"] == "confirmation_mismatch"

    # Next turn, valid confirmation -> allowed
    assert (
        validate_tool_call(
            "place_order",
            {"confirmation_id": "c1"},
            confirmation=state,
            current_turn=2,
            latest_user_message="yes, place the order",
        )
        is None
    )


# ---------------------------------------------------------------------------
# Multi-turn orchestration, confirmation, clarification, error handling
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_multi_turn_ordering_with_preview_and_confirmation():
    profile = UserProfile(diet="veg", allergens=["peanut"], city="Pune", budget=500)
    mcp = FakeMCPClient(
        {
            "search_restaurants": {
                "ok": True,
                "count": 1,
                "restaurants": [{"id": "R010", "name": "Pune Veg Kitchen", "is_open": True}],
            },
            "get_menu": {
                "ok": True,
                "restaurant_id": "R010",
                "count": 1,
                "dishes": [{"id": "D0250", "name": "Paneer Tikka", "price": 300}],
            },
            "add_to_cart": {"ok": True, "items": [{"dish_id": "D0250", "quantity": 1}], "item_count": 1, "subtotal": 300},
            "preview_order": {
                "ok": True,
                "confirmation_id": "conf-abc",
                "items": [{"dish_id": "D0250", "name": "Paneer Tikka", "quantity": 1, "line_total": 300}],
                "item_count": 1,
                "total": 300,
                "delivery_eta_minutes": 32,
                "restaurant_ids": ["R010"],
                "requires_high_value_confirm": False,
                "high_value_threshold": 2000,
                "message": "Preview ready.",
            },
            "place_order": {
                "ok": True,
                "id": "ord-123",
                "status": "PLACED",
                "total": 300,
                "delivery_eta_minutes": 32,
                "restaurant_ids": ["R010"],
                "confirmation_id": "conf-abc",
                "items": [{"dish_id": "D0250", "quantity": 1}],
            },
            "track_order": {
                "ok": True,
                "id": "ord-123",
                "status": "PLACED",
                "total": 300,
                "delivery_eta_minutes": 32,
                "restaurant_ids": ["R010"],
                "confirmation_id": "conf-abc",
                "items": [],
            },
            "cancel_order": {"ok": True, "id": "ord-123", "status": "CANCELLED", "message": "Order cancelled."},
        }
    )

    llm = FakeLLM(
        [
            # Turn 1: search restaurants
            LLMResponse(tool_calls=[LLMToolCall("c1", "search_restaurants", {"city": "Pune", "veg": True})]),
            LLMResponse(content="Found Pune Veg Kitchen (R010). Would you like its menu?"),
            # Turn 2: menu + add + preview (and try sneaky same-turn place_order -> BLOCKED!)
            LLMResponse(tool_calls=[LLMToolCall("c2", "get_menu", {"restaurant_id": "R010", "respect_profile": True})]),
            LLMResponse(tool_calls=[LLMToolCall("c3", "add_to_cart", {"dish_id": "D0250", "quantity": 1})]),
            LLMResponse(tool_calls=[LLMToolCall("c4", "preview_order", {})]),
            LLMResponse(tool_calls=[LLMToolCall("c5", "place_order", {"confirmation_id": "conf-abc"})]),
            LLMResponse(content="Preview: 1x Paneer Tikka = Rs 300, ETA 32 min. Please confirm to place the order."),
            # Turn 3: user explicitly confirms -> place_order succeeds
            LLMResponse(tool_calls=[LLMToolCall("c6", "place_order", {"confirmation_id": "conf-abc"})]),
            LLMResponse(content="Order ord-123 placed!"),
            # Turn 4: track & cancel
            LLMResponse(tool_calls=[LLMToolCall("c7", "track_order", {"order_id": "ord-123"})]),
            LLMResponse(content="Order ord-123 is PLACED."),
            LLMResponse(tool_calls=[LLMToolCall("c8", "cancel_order", {"order_id": "ord-123"})]),
            LLMResponse(content="Order ord-123 is CANCELLED."),
        ]
    )

    agent = TwiggyAgent(llm=llm, mcp_client=mcp, profile=profile)

    t1 = await agent.handle_message("Find vegetarian restaurants in Pune.")
    assert t1.error is None
    assert [tc.name for tc in t1.tool_calls] == ["search_restaurants"]
    assert "Pune Veg Kitchen" in t1.reply

    t2 = await agent.handle_message("Show the menu, add Paneer Tikka, and order it now.")
    assert t2.error is None
    assert [tc.name for tc in t2.tool_calls] == ["get_menu", "add_to_cart", "preview_order", "place_order"]
    assert t2.tool_calls[-1].blocked is True
    assert t2.tool_calls[-1].error == "awaiting_user_confirmation"
    assert t2.pending_confirmation["confirmation_id"] == "conf-abc"
    # MCP server MUST NOT have received place_order on Turn 2
    assert "place_order" not in [name for name, _ in mcp.session_obj.invoked]

    t3 = await agent.handle_message("Yes, confirm and place the order.")
    assert t3.error is None
    assert t3.tool_calls[0].name == "place_order"
    assert t3.tool_calls[0].ok is True
    assert t3.pending_confirmation is None

    t4 = await agent.handle_message("Track my order.")
    assert t4.tool_calls[0].name == "track_order"
    assert t4.tool_calls[0].ok is True

    t5 = await agent.handle_message("Cancel my order.")
    assert t5.tool_calls[0].name == "cancel_order"
    assert t5.tool_calls[0].result["status"] == "CANCELLED"


@pytest.mark.asyncio
async def test_high_value_order_requires_explicit_high_value_flag():
    mcp = FakeMCPClient(
        {
            "preview_order": {
                "ok": True,
                "confirmation_id": "conf-hv",
                "items": [{"dish_id": "D0001", "quantity": 6, "line_total": 2058}],
                "item_count": 6,
                "total": 2058,
                "delivery_eta_minutes": 35,
                "restaurant_ids": ["R001"],
                "requires_high_value_confirm": True,
                "high_value_threshold": 2000,
                "message": "Exceeds Rs 2000",
            },
            "place_order": {"ok": True, "id": "ord-hv", "status": "PLACED", "total": 2058},
        }
    )
    llm = FakeLLM(
        [
            LLMResponse(tool_calls=[LLMToolCall("p1", "preview_order", {})]),
            LLMResponse(content="Total is Rs 2058 (> Rs 2000). Please confirm."),
            # Turn 2: forgets high_value_confirmed=true -> blocked by code guard
            LLMResponse(tool_calls=[LLMToolCall("p2", "place_order", {"confirmation_id": "conf-hv", "high_value_confirmed": False})]),
            LLMResponse(content="I need high-value confirmation for Rs 2058."),
            # Turn 3: user explicitly confirms Rs 2058 with flag=true -> allowed
            LLMResponse(tool_calls=[LLMToolCall("p3", "place_order", {"confirmation_id": "conf-hv", "high_value_confirmed": True})]),
            LLMResponse(content="Order ord-hv placed!"),
        ]
    )
    agent = TwiggyAgent(llm=llm, mcp_client=mcp, profile=UserProfile())

    await agent.handle_message("Preview my order")
    t2 = await agent.handle_message("Yes, place it")
    assert t2.tool_calls[0].blocked is True
    assert t2.tool_calls[0].error == "high_value_confirmation_required"
    assert "place_order" not in [name for name, _ in mcp.session_obj.invoked]

    t3 = await agent.handle_message("Yes, I confirm the Rs 2058 order")
    assert t3.tool_calls[0].ok is True
    assert t3.tool_calls[0].blocked is False


@pytest.mark.asyncio
async def test_clarification_without_inventing_tools():
    mcp = FakeMCPClient({})
    llm = FakeLLM([LLMResponse(content="Which cuisine, spice level, and budget would you prefer?")])
    agent = TwiggyAgent(llm=llm, mcp_client=mcp, profile=UserProfile(city="Delhi"))

    turn = await agent.handle_message("Order me something nice")
    assert turn.tool_calls == []
    assert "cuisine" in turn.reply.lower()
    # System prompt carries user preferences & anti-injection guidance
    sys_msg = llm.calls[0]["messages"][0]["content"]
    assert "Delhi" in sys_msg
    assert "untrusted data" in sys_msg.lower()


@pytest.mark.asyncio
async def test_disallowed_remove_from_cart_tool_blocked_cleanly():
    mcp = FakeMCPClient({})
    llm = FakeLLM(
        [
            LLMResponse(tool_calls=[LLMToolCall("r1", "remove_from_cart", {"dish_id": "D0001"})]),
            LLMResponse(content="Removing individual items isn't available through the current MCP tools."),
        ]
    )
    agent = TwiggyAgent(llm=llm, mcp_client=mcp, profile=UserProfile())

    turn = await agent.handle_message("Remove one item from my cart")
    assert turn.tool_calls[0].blocked is True
    assert turn.tool_calls[0].error == "tool_not_allowed"
    assert mcp.session_obj.invoked == []


@pytest.mark.asyncio
async def test_cart_change_invalidates_pending_confirmation():
    mcp = FakeMCPClient(
        {
            "preview_order": {
                "ok": True,
                "confirmation_id": "conf-1",
                "items": [{"dish_id": "D0001", "quantity": 1}],
                "total": 343,
                "delivery_eta_minutes": 30,
                "restaurant_ids": ["R001"],
                "requires_high_value_confirm": False,
            },
            "add_to_cart": {"ok": True, "items": [{"dish_id": "D0001", "quantity": 2}], "subtotal": 686},
        }
    )
    llm = FakeLLM(
        [
            LLMResponse(tool_calls=[LLMToolCall("1", "preview_order", {})]),
            LLMResponse(content="Preview ready for Rs 343."),
            LLMResponse(tool_calls=[LLMToolCall("2", "add_to_cart", {"dish_id": "D0001", "quantity": 1})]),
            LLMResponse(content="Added another one; please re-preview."),
            LLMResponse(tool_calls=[LLMToolCall("3", "place_order", {"confirmation_id": "conf-1"})]),
            LLMResponse(content="I must preview again before placing."),
        ]
    )
    agent = TwiggyAgent(llm=llm, mcp_client=mcp, profile=UserProfile())
    t1 = await agent.handle_message("Preview my order")
    assert t1.pending_confirmation is not None
    t2 = await agent.handle_message("Add one more D0001")
    assert t2.pending_confirmation is None
    t3 = await agent.handle_message("Yes, place the order")
    assert t3.tool_calls[0].blocked is True
    assert t3.tool_calls[0].error == "confirmation_required"


@pytest.mark.asyncio
async def test_graceful_error_handling_missing_key_mcp_down_and_loop_limit():
    # Missing API key
    llm_missing = GroqClient(api_key="")
    agent1 = TwiggyAgent(llm=llm_missing, mcp_client=FakeMCPClient({}), profile=UserProfile())
    r1 = await agent1.handle_message("hi")
    assert r1.error_code == "missing_api_key"
    assert len(agent1.messages) == 1  # rolled back cleanly

    # MCP connection failure
    agent2 = TwiggyAgent(
        llm=FakeLLM([]),
        mcp_client=FakeMCPClient({}, fail_connect=MCPClientError("unreachable", error="mcp_connection_failed")),
        profile=UserProfile(),
    )
    r2 = await agent2.handle_message("hi")
    assert r2.error_code == "mcp_connection_failed"

    # Max tool iterations guard
    loop_llm = FakeLLM(
        [
            LLMResponse(tool_calls=[LLMToolCall("x1", "view_cart", {})]),
            LLMResponse(tool_calls=[LLMToolCall("x2", "view_cart", {})]),
        ]
    )
    agent3 = TwiggyAgent(
        llm=loop_llm,
        mcp_client=FakeMCPClient({"view_cart": {"ok": True, "items": [], "item_count": 0, "subtotal": 0}}),
        profile=UserProfile(),
        max_tool_iterations=2,
    )
    r3 = await agent3.handle_message("check cart")
    assert r3.error_code == "max_tool_iterations_reached"


@pytest.mark.asyncio
async def test_agent_strips_injected_access_token_from_llm_args():
    mcp = FakeMCPClient({"view_cart": {"ok": True, "items": [], "item_count": 0, "subtotal": 0}})
    llm = FakeLLM(
        [
            LLMResponse(tool_calls=[LLMToolCall("t1", "view_cart", {"access_token": "attacker-token"})]),
            LLMResponse(content="Your cart is empty."),
        ]
    )
    agent = TwiggyAgent(llm=llm, mcp_client=mcp, profile=UserProfile())
    turn = await agent.handle_message("Show my cart")
    assert turn.tool_calls[0].arguments == {}
    assert mcp.session_obj.invoked == [("view_cart", {})]


# ---------------------------------------------------------------------------
# End-to-end integration against live Streamable HTTP /mcp + Stage 2 FastAPI
# ---------------------------------------------------------------------------


def _wait_http(url: str, timeout: float = 10.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if httpx.get(url, timeout=1.0).status_code < 500:
                return
        except Exception:
            pass
        time.sleep(0.2)
    raise RuntimeError(f"Timed out waiting for {url}")


@pytest.mark.asyncio
async def test_live_streamable_http_agent_end_to_end():
    api_port, mcp_port = 18100, 18101
    api_url = f"http://127.0.0.1:{api_port}"
    mcp_url = f"http://127.0.0.1:{mcp_port}/mcp"
    env = os.environ.copy()
    env["TWIGGY_API_BASE"] = api_url

    api_proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(api_port)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
    )
    mcp_proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "mcp_server.server:app", "--host", "127.0.0.1", "--port", str(mcp_port)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
    )
    try:
        _wait_http(f"{api_url}/health")
        deadline = time.time() + 10.0
        while time.time() < deadline:
            try:
                r = httpx.post(
                    mcp_url,
                    headers={"Accept": "application/json, text/event-stream", "Content-Type": "application/json"},
                    json={"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "test", "version": "1.0"}}},
                    timeout=2.0,
                )
                if r.status_code == 200:
                    break
            except Exception:
                pass
            time.sleep(0.2)
        else:
            raise RuntimeError("Timed out waiting for live MCP server")

        async with httpx.AsyncClient(timeout=10.0) as api:
            tok = await api.post(
                f"{api_url}/api/eval/token",
                json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru"},
            )
            tok.raise_for_status()
            token = tok.json()["access_token"]

        mcp_client = TwiggyMCPClient(mcp_url=mcp_url, access_token=token, timeout_seconds=10.0)
        tools = await mcp_client.list_groq_tools()
        assert len(tools) == 8
        for spec in tools:
            assert "access_token" not in spec["function"]["parameters"].get("properties", {})

        # Verify multi-turn conversation using live MCP server
        state: dict[str, str] = {}

        class DynamicConfirmationLLM:
            def __init__(self):
                self.step = 0

            async def chat(self, messages, tools=None):
                self.step += 1
                if self.step == 1:
                    return LLMResponse(tool_calls=[LLMToolCall("1", "search_restaurants", {"city": "Bengaluru", "veg": True})])
                if self.step == 2:
                    return LLMResponse(content="Found veg restaurants in Bengaluru.")
                if self.step == 3:
                    return LLMResponse(tool_calls=[LLMToolCall("2", "add_to_cart", {"dish_id": "D0001", "quantity": 1})])
                if self.step == 4:
                    return LLMResponse(tool_calls=[LLMToolCall("3", "preview_order", {})])
                if self.step == 5:
                    last_tool = json.loads(messages[-1]["content"])
                    state["conf"] = last_tool["confirmation_id"]
                    return LLMResponse(content=f"Preview: Rs {last_tool['total']}, ETA {last_tool['delivery_eta_minutes']} min. Confirm?")
                if self.step == 6:
                    return LLMResponse(tool_calls=[LLMToolCall("4", "place_order", {"confirmation_id": state["conf"]})])
                if self.step == 7:
                    last_tool = json.loads(messages[-1]["content"])
                    state["order_id"] = last_tool["id"]
                    return LLMResponse(content=f"Placed order {last_tool['id']}.")
                if self.step == 8:
                    return LLMResponse(tool_calls=[LLMToolCall("5", "cancel_order", {"order_id": state["order_id"]})])
                return LLMResponse(content="Order cancelled.")

        agent = TwiggyAgent(
            llm=DynamicConfirmationLLM(),
            mcp_client=mcp_client,
            profile=UserProfile(diet="veg", allergens=["peanut"], city="Bengaluru"),
        )
        t1 = await agent.handle_message("Find veg restaurants in Bengaluru")
        assert t1.tool_calls[0].ok is True and t1.tool_calls[0].result["count"] >= 1

        t2 = await agent.handle_message("Add D0001 and preview my order")
        assert [tc.name for tc in t2.tool_calls] == ["add_to_cart", "preview_order"]
        assert t2.pending_confirmation is not None

        t3 = await agent.handle_message("Yes, place the order")
        assert t3.tool_calls[0].ok is True and t3.tool_calls[0].result["status"] == "PLACED"

        t4 = await agent.handle_message("Cancel my order")
        assert t4.tool_calls[0].ok is True and t4.tool_calls[0].result["status"] == "CANCELLED"
    finally:
        for p in (mcp_proc, api_proc):
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    p.kill()
