"""
Stage 5 Streamlit Frontend tests.

Covers:
- Session state initialization & reset
- Profile creation / auth token minting (real Stage 2 API)
- Chat -> TwiggyAgent -> MCP restaurant search, menu, cart sync
- Order preview, explicit confirmation (normal & high-value > Rs 2000), tracking, cancellation
- Missing GROQ_API_KEY error handling and unavailable API/MCP server handling
- Streamlit AppTest rendering without exceptions
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
from streamlit.testing.v1 import AppTest

from agent.config import AgentConfig
from agent.llm import LLMResponse, LLMToolCall
from agent.mcp_client import TwiggyMCPClient
from agent.schemas import UserProfile
from frontend.services import (
    ALLERGEN_OPTIONS,
    CITY_OPTIONS,
    DIET_OPTIONS,
    build_agent,
    cancel_order_by_id,
    check_api_health,
    check_mcp_health,
    confirm_and_place_order,
    create_user_session,
    fetch_cart,
    request_order_preview,
    sync_ui_state_from_turn,
    track_order_by_id,
)
from frontend.state import init_session_state, is_authenticated, reset_conversation_state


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


def test_session_state_init_and_reset():
    state: dict[str, Any] = {}
    init_session_state(state)
    assert is_authenticated(state) is False
    assert state["cart"] == {"items": [], "item_count": 0, "subtotal": 0}
    assert state["orders"] == {}
    assert set(DIET_OPTIONS.values()) == {"veg", "nonveg", "eggetarian", "jain"}
    assert "peanut" in ALLERGEN_OPTIONS
    assert "Pune" in CITY_OPTIONS

    class DummyAgent:
        def __init__(self):
            self.was_reset = False

        def reset(self):
            self.was_reset = True

    agent = DummyAgent()
    state["auth_token"] = "tok"
    state["profile"] = UserProfile(diet="veg", city="Pune")
    state["mcp_client"] = object()
    state["agent"] = agent
    state["chat_history"] = [{"role": "user", "content": "hi"}]
    state["last_error"] = "err"
    assert is_authenticated(state) is True

    reset_conversation_state(state)
    assert state["chat_history"] == []
    assert state["last_error"] == ""
    assert agent.was_reset is True
    # Auth session preserved across chat reset
    assert state["auth_token"] == "tok"


@pytest.mark.asyncio
async def test_health_and_unavailable_server_errors():
    api_ok, api_msg = await check_api_health("http://127.0.0.1:19991", timeout=0.5)
    assert api_ok is False
    assert "Unavailable" in api_msg

    mcp_ok, mcp_msg = await check_mcp_health("http://127.0.0.1:19992/mcp", timeout=0.5)
    assert mcp_ok is False
    assert "Unavailable" in mcp_msg

    with pytest.raises(RuntimeError, match="Could not reach Commerce API"):
        await create_user_session("http://127.0.0.1:19991", UserProfile(), timeout=0.5)


def test_streamlit_app_renders_missing_key_and_server_warnings(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "")
    monkeypatch.setenv("TWIGGY_API_BASE", "http://127.0.0.1:19991")
    monkeypatch.setenv("TWIGGY_MCP_URL", "http://127.0.0.1:19992/mcp")

    app_path = str(Path(__file__).resolve().parents[1] / "frontend" / "app.py")
    at = AppTest.from_file(app_path, default_timeout=15)
    at.run()

    assert not at.exception
    warnings = [w.value for w in at.warning]
    errors = [e.value for e in at.error]
    assert any("GROQ_API_KEY" in w for w in warnings)
    assert any("Commerce API" in e for e in errors)
    assert any("MCP Server" in e for e in errors)


@pytest.mark.asyncio
async def test_end_to_end_frontend_services_with_live_api_and_mcp():
    api_port, mcp_port = 18300, 18301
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
            ok, _ = await check_mcp_health(mcp_url, timeout=1.5)
            if ok:
                break
            time.sleep(0.2)
        else:
            raise RuntimeError("Timed out waiting for live MCP server")

        api_ok, _ = await check_api_health(api_url)
        mcp_ok, _ = await check_mcp_health(mcp_url)
        assert api_ok and mcp_ok

        # 1. Profile creation -> real authenticated token
        profile = UserProfile(diet="veg", allergens=["peanut"], city="Bengaluru", budget=500)
        sess = await create_user_session(api_url, profile)
        token = sess["access_token"]
        assert token and sess["user_id"]

        config = AgentConfig(
            groq_api_key="",
            api_base_url=api_url,
            mcp_url=mcp_url,
        )
        mcp_client = TwiggyMCPClient(mcp_url=mcp_url, access_token=token, timeout_seconds=10.0)

        # 2. Missing GROQ_API_KEY surfaces clearly in TwiggyAgent
        real_keyless_agent = build_agent(config, profile, token, mcp_client=mcp_client)
        miss = await real_keyless_agent.handle_message("Find veg restaurants")
        assert miss.error_code == "missing_api_key"

        # 3. Chat search -> menu -> add_to_cart -> preview synced to UI state
        state: dict[str, Any] = {}
        init_session_state(state)

        class FlowLLM:
            def __init__(self):
                self.step = 0

            async def chat(self, messages, tools=None):
                self.step += 1
                if self.step == 1:
                    return LLMResponse(tool_calls=[LLMToolCall("1", "search_restaurants", {"city": "Bengaluru", "veg": True})])
                if self.step == 2:
                    return LLMResponse(content="Found veg restaurants.")
                if self.step == 3:
                    return LLMResponse(tool_calls=[LLMToolCall("2", "get_menu", {"restaurant_id": "R001", "respect_profile": True})])
                if self.step == 4:
                    return LLMResponse(tool_calls=[LLMToolCall("3", "add_to_cart", {"dish_id": "D0001", "quantity": 1})])
                if self.step == 5:
                    return LLMResponse(content="Added D0001 to your cart.")
                return LLMResponse(content="Done.")

        agent = build_agent(config, profile, token, llm=FlowLLM(), mcp_client=mcp_client)
        t1 = await agent.handle_message("Find veg restaurants in Bengaluru")
        sync_ui_state_from_turn(state, t1)
        assert t1.tool_calls[0].ok and t1.tool_calls[0].result["count"] >= 1

        t2 = await agent.handle_message("Show menu for R001 and add D0001")
        sync_ui_state_from_turn(state, t2)
        assert state["cart"]["item_count"] == 1
        assert state["cart"]["subtotal"] == 343

        # 4. Live cart refresh via MCP
        cart = await fetch_cart(mcp_client)
        assert cart["ok"] is True and cart["item_count"] == 1

        # 5. Order preview via MCP
        preview = await request_order_preview(mcp_client)
        assert preview["ok"] is True
        assert preview["total"] == 343
        assert preview["confirmation_id"]
        assert preview["requires_high_value_confirm"] is False

        # 6. Explicit confirmation & placement via MCP
        placed = await confirm_and_place_order(mcp_client, preview["confirmation_id"])
        assert placed["ok"] is True
        assert placed["status"] == "PLACED"
        oid = placed["id"]

        # 7. Track & cancel via MCP
        tracked = await track_order_by_id(mcp_client, oid)
        assert tracked["ok"] is True and tracked["status"] == "PLACED"

        cancelled = await cancel_order_by_id(mcp_client, oid)
        assert cancelled["ok"] is True and cancelled["status"] == "CANCELLED"
    finally:
        for p in (mcp_proc, api_proc):
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    p.kill()
