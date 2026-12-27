"""
Stage 3 MCP tests: all 8 tools, auth, ownership, confirmation expiry, invalid inputs.

Uses the real FastAPI app via httpx ASGI transport (no duplicated business logic)
and the MCP server in-process via mcp.Client.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
import pytest_asyncio
from mcp import Client

from app.main import app as fastapi_app
from mcp_server.commerce_client import CommerceClient, set_commerce_client
from mcp_server.server import create_app, mcp


VEG_DISH = "D0001"
NONVEG_DISH = "D0002"
PEANUT_DISH = "D0010"
OPEN_RESTAURANT = "R001"
CLOSED_RESTAURANT = "R013"

TOOL_NAMES = [
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
]


def _structured(result) -> dict[str, Any]:
    """Extract structured tool payload from CallToolResult."""
    if getattr(result, "structured_content", None):
        return dict(result.structured_content)
    # Fallback: parse text content JSON
    for block in result.content or []:
        text = getattr(block, "text", None)
        if text:
            return json.loads(text)
    raise AssertionError(f"No structured content in result: {result!r}")


async def _call(client: Client, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    result = await client.call_tool(name, arguments)
    return _structured(result)


async def _mint_token(
    http: httpx.AsyncClient,
    *,
    diet: str = "veg",
    allergens: list[str] | None = None,
    city: str = "Bengaluru",
) -> str:
    resp = await http.post(
        "/api/eval/token",
        json={"diet": diet, "allergens": allergens or [], "city": city},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["access_token"]


@pytest_asyncio.fixture()
async def api_http():
    transport = httpx.ASGITransport(app=fastapi_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        yield http


class _InProcessMCP:
    """Open/close Client(mcp) within a single task to avoid anyio teardown errors."""

    def __init__(self, server):
        self._server = server

    async def list_tools(self):
        async with Client(self._server) as client:
            return await client.list_tools()

    async def call_tool(self, name: str, arguments: dict[str, Any]):
        async with Client(self._server) as client:
            return await client.call_tool(name, arguments)


@pytest_asyncio.fixture()
async def mcp_client(api_http: httpx.AsyncClient):
    # Point MCP commerce client at the FastAPI ASGI app (no network).
    set_commerce_client(CommerceClient(base_url="http://test", client=api_http))
    try:
        yield _InProcessMCP(mcp)
    finally:
        # Restore default client for other processes.
        set_commerce_client(CommerceClient())


@pytest.mark.asyncio
async def test_lists_all_eight_tools(mcp_client: _InProcessMCP):
    tools = await mcp_client.list_tools()
    names = sorted(t.name for t in tools.tools)
    assert names == sorted(TOOL_NAMES)
    # Each tool exposes a typed input schema
    for tool in tools.tools:
        assert tool.input_schema is not None
        assert tool.input_schema.get("type") == "object"


@pytest.mark.asyncio
async def test_auth_required_without_token(mcp_client: Client):
    data = await _call(mcp_client, "view_cart", {})
    assert data["ok"] is False
    assert data["error"] == "unauthorized"


@pytest.mark.asyncio
async def test_auth_rejects_invalid_token(mcp_client: Client):
    data = await _call(mcp_client, "view_cart", {"access_token": "bogus-token"})
    assert data["ok"] is False
    assert data["status_code"] == 401


@pytest.mark.asyncio
async def test_search_restaurants(mcp_client: Client, api_http: httpx.AsyncClient):
    token = await _mint_token(api_http)
    data = await _call(
        mcp_client,
        "search_restaurants",
        {
            "access_token": token,
            "city": "Bengaluru",
            "veg": True,
            "min_rating": 3.0,
            "max_price_band": 4,
        },
    )
    assert data["ok"] is True
    assert data["count"] >= 1
    assert all(r["city"] == "Bengaluru" for r in data["restaurants"])
    assert all(r["is_open"] for r in data["restaurants"])


@pytest.mark.asyncio
async def test_get_menu(mcp_client: Client, api_http: httpx.AsyncClient):
    token = await _mint_token(api_http)
    data = await _call(
        mcp_client,
        "get_menu",
        {"access_token": token, "restaurant_id": OPEN_RESTAURANT},
    )
    assert data["ok"] is True
    assert data["count"] == 25
    assert data["dishes"][0]["id"] == "D0001"


@pytest.mark.asyncio
async def test_get_menu_invalid_restaurant(mcp_client: Client, api_http: httpx.AsyncClient):
    token = await _mint_token(api_http)
    data = await _call(
        mcp_client,
        "get_menu",
        {"access_token": token, "restaurant_id": "R999"},
    )
    assert data["ok"] is False
    assert data["status_code"] == 404


@pytest.mark.asyncio
async def test_add_view_cart(mcp_client: Client, api_http: httpx.AsyncClient):
    token = await _mint_token(api_http)
    added = await _call(
        mcp_client,
        "add_to_cart",
        {"access_token": token, "dish_id": VEG_DISH, "quantity": 2},
    )
    assert added["ok"] is True
    assert added["item_count"] == 2
    assert added["subtotal"] == 343 * 2

    viewed = await _call(mcp_client, "view_cart", {"access_token": token})
    assert viewed["ok"] is True
    assert len(viewed["items"]) == 1


@pytest.mark.asyncio
async def test_diet_restriction_via_mcp(mcp_client: Client, api_http: httpx.AsyncClient):
    token = await _mint_token(api_http, diet="veg")
    data = await _call(
        mcp_client,
        "add_to_cart",
        {"access_token": token, "dish_id": NONVEG_DISH, "quantity": 1},
    )
    assert data["ok"] is False
    assert data["error"] == "diet_restriction"


@pytest.mark.asyncio
async def test_allergen_restriction_via_mcp(mcp_client: Client, api_http: httpx.AsyncClient):
    token = await _mint_token(api_http, diet="veg", allergens=["peanuts"])
    data = await _call(
        mcp_client,
        "add_to_cart",
        {"access_token": token, "dish_id": PEANUT_DISH, "quantity": 1},
    )
    assert data["ok"] is False
    assert data["error"] == "allergen_restriction"


@pytest.mark.asyncio
async def test_closed_restaurant_via_mcp(mcp_client: Client, api_http: httpx.AsyncClient):
    token = await _mint_token(api_http, diet="nonveg")
    menu = await _call(
        mcp_client,
        "get_menu",
        {"access_token": token, "restaurant_id": CLOSED_RESTAURANT},
    )
    assert menu["ok"] is True
    dish_id = menu["dishes"][0]["id"]

    data = await _call(
        mcp_client,
        "add_to_cart",
        {"access_token": token, "dish_id": dish_id, "quantity": 1},
    )
    assert data["ok"] is False
    assert data["error"] == "restaurant_closed"


@pytest.mark.asyncio
async def test_preview_place_track_cancel(mcp_client: Client, api_http: httpx.AsyncClient):
    token = await _mint_token(api_http)
    await _call(
        mcp_client,
        "add_to_cart",
        {"access_token": token, "dish_id": VEG_DISH, "quantity": 1},
    )

    preview = await _call(mcp_client, "preview_order", {"access_token": token})
    assert preview["ok"] is True
    assert preview["confirmation_id"]
    assert preview["total"] == 343
    assert preview["delivery_eta_minutes"] > 0

    placed = await _call(
        mcp_client,
        "place_order",
        {
            "access_token": token,
            "confirmation_id": preview["confirmation_id"],
        },
    )
    assert placed["ok"] is True
    assert placed["status"] == "PLACED"
    order_id = placed["id"]

    tracked = await _call(
        mcp_client,
        "track_order",
        {"access_token": token, "order_id": order_id},
    )
    assert tracked["ok"] is True
    assert tracked["id"] == order_id

    # New order to cancel
    await _call(
        mcp_client,
        "add_to_cart",
        {"access_token": token, "dish_id": VEG_DISH, "quantity": 1},
    )
    preview2 = await _call(mcp_client, "preview_order", {"access_token": token})
    placed2 = await _call(
        mcp_client,
        "place_order",
        {
            "access_token": token,
            "confirmation_id": preview2["confirmation_id"],
        },
    )
    cancelled = await _call(
        mcp_client,
        "cancel_order",
        {"access_token": token, "order_id": placed2["id"]},
    )
    assert cancelled["ok"] is True
    assert cancelled["status"] == "CANCELLED"


@pytest.mark.asyncio
async def test_invalid_confirmation_rejected(mcp_client: Client, api_http: httpx.AsyncClient):
    token = await _mint_token(api_http)
    await _call(
        mcp_client,
        "add_to_cart",
        {"access_token": token, "dish_id": VEG_DISH, "quantity": 1},
    )
    data = await _call(
        mcp_client,
        "place_order",
        {
            "access_token": token,
            "confirmation_id": "00000000-0000-0000-0000-000000000000",
        },
    )
    assert data["ok"] is False
    assert data["error"] in ("invalid_confirmation", "confirmation_expired")


@pytest.mark.asyncio
async def test_used_confirmation_expired(mcp_client: Client, api_http: httpx.AsyncClient):
    token = await _mint_token(api_http)
    await _call(
        mcp_client,
        "add_to_cart",
        {"access_token": token, "dish_id": VEG_DISH, "quantity": 1},
    )
    preview = await _call(mcp_client, "preview_order", {"access_token": token})
    conf = preview["confirmation_id"]

    first = await _call(
        mcp_client,
        "place_order",
        {"access_token": token, "confirmation_id": conf},
    )
    assert first["ok"] is True

    # Re-add so place is attempted again with the same (used) confirmation
    await _call(
        mcp_client,
        "add_to_cart",
        {"access_token": token, "dish_id": VEG_DISH, "quantity": 1},
    )
    # Need a matching fingerprint — use same qty; confirmation is already used
    second = await _call(
        mcp_client,
        "place_order",
        {"access_token": token, "confirmation_id": conf},
    )
    assert second["ok"] is False
    assert second["error"] == "confirmation_expired"
    assert "expired" in second["message"].lower() or "used" in second["message"].lower()


@pytest.mark.asyncio
async def test_stale_confirmation_when_cart_changes(
    mcp_client: Client, api_http: httpx.AsyncClient
):
    token = await _mint_token(api_http)
    await _call(
        mcp_client,
        "add_to_cart",
        {"access_token": token, "dish_id": VEG_DISH, "quantity": 1},
    )
    preview = await _call(mcp_client, "preview_order", {"access_token": token})
    conf = preview["confirmation_id"]

    # Change cart after preview → confirmation expired/stale
    await _call(
        mcp_client,
        "add_to_cart",
        {"access_token": token, "dish_id": VEG_DISH, "quantity": 1},
    )
    data = await _call(
        mcp_client,
        "place_order",
        {"access_token": token, "confirmation_id": conf},
    )
    assert data["ok"] is False
    assert data["error"] == "confirmation_expired"


@pytest.mark.asyncio
async def test_ownership_track_order(mcp_client: Client, api_http: httpx.AsyncClient):
    t1 = await _mint_token(api_http)
    t2 = await _mint_token(api_http)

    await _call(
        mcp_client, "add_to_cart", {"access_token": t1, "dish_id": VEG_DISH, "quantity": 1}
    )
    preview = await _call(mcp_client, "preview_order", {"access_token": t1})
    placed = await _call(
        mcp_client,
        "place_order",
        {"access_token": t1, "confirmation_id": preview["confirmation_id"]},
    )
    order_id = placed["id"]

    forbidden = await _call(
        mcp_client,
        "track_order",
        {"access_token": t2, "order_id": order_id},
    )
    assert forbidden["ok"] is False
    assert forbidden["status_code"] == 403


@pytest.mark.asyncio
async def test_high_value_confirmation_flag(mcp_client: Client, api_http: httpx.AsyncClient):
    token = await _mint_token(api_http)
    await _call(
        mcp_client,
        "add_to_cart",
        {"access_token": token, "dish_id": VEG_DISH, "quantity": 6},
    )
    preview = await _call(mcp_client, "preview_order", {"access_token": token})
    assert preview["ok"] is True
    assert preview["requires_high_value_confirm"] is True
    assert preview["total"] > 2000

    denied = await _call(
        mcp_client,
        "place_order",
        {
            "access_token": token,
            "confirmation_id": preview["confirmation_id"],
            "high_value_confirmed": False,
        },
    )
    assert denied["ok"] is False
    assert denied["error"] == "high_value_confirmation_required"

    ok = await _call(
        mcp_client,
        "place_order",
        {
            "access_token": token,
            "confirmation_id": preview["confirmation_id"],
            "high_value_confirmed": True,
        },
    )
    assert ok["ok"] is True


@pytest.mark.asyncio
async def test_ownership_place_and_cancel_order(
    mcp_client: _InProcessMCP, api_http: httpx.AsyncClient
):
    t1 = await _mint_token(api_http)
    t2 = await _mint_token(api_http)

    await _call(
        mcp_client, "add_to_cart", {"access_token": t1, "dish_id": VEG_DISH, "quantity": 1}
    )
    await _call(
        mcp_client, "add_to_cart", {"access_token": t2, "dish_id": VEG_DISH, "quantity": 1}
    )
    preview1 = await _call(mcp_client, "preview_order", {"access_token": t1})

    # User 2 cannot place an order using User 1's confirmation_id.
    stolen = await _call(
        mcp_client,
        "place_order",
        {"access_token": t2, "confirmation_id": preview1["confirmation_id"]},
    )
    assert stolen["ok"] is False
    assert stolen["status_code"] == 403

    # User 1 places order; User 2 cannot cancel it.
    placed = await _call(
        mcp_client,
        "place_order",
        {"access_token": t1, "confirmation_id": preview1["confirmation_id"]},
    )
    assert placed["ok"] is True
    forbidden = await _call(
        mcp_client,
        "cancel_order",
        {"access_token": t2, "order_id": placed["id"]},
    )
    assert forbidden["ok"] is False
    assert forbidden["status_code"] == 403


@pytest.mark.asyncio
async def test_cancel_rules_out_for_delivery_and_double_cancel(
    mcp_client: _InProcessMCP, api_http: httpx.AsyncClient
):
    token = await _mint_token(api_http)
    headers = {"Authorization": f"Bearer {token}"}

    # Order 1: advance to OUT_FOR_DELIVERY via Stage 2 simulator API
    await _call(
        mcp_client, "add_to_cart", {"access_token": token, "dish_id": VEG_DISH, "quantity": 1}
    )
    prev1 = await _call(mcp_client, "preview_order", {"access_token": token})
    ord1 = await _call(
        mcp_client,
        "place_order",
        {"access_token": token, "confirmation_id": prev1["confirmation_id"]},
    )
    for _ in range(3):  # PLACED -> ACCEPTED -> PREPARING -> OUT_FOR_DELIVERY
        resp = await api_http.post(f"/api/orders/{ord1['id']}/simulate", headers=headers)
        assert resp.status_code == 200
    assert resp.json()["status"] == "OUT_FOR_DELIVERY"

    denied = await _call(
        mcp_client, "cancel_order", {"access_token": token, "order_id": ord1["id"]}
    )
    assert denied["ok"] is False
    assert denied["error"] == "not_cancellable"

    # Order 2: cancel once, second cancel rejected
    await _call(
        mcp_client, "add_to_cart", {"access_token": token, "dish_id": VEG_DISH, "quantity": 1}
    )
    prev2 = await _call(mcp_client, "preview_order", {"access_token": token})
    ord2 = await _call(
        mcp_client,
        "place_order",
        {"access_token": token, "confirmation_id": prev2["confirmation_id"]},
    )
    first = await _call(
        mcp_client, "cancel_order", {"access_token": token, "order_id": ord2["id"]}
    )
    assert first["ok"] is True
    assert first["status"] == "CANCELLED"

    second = await _call(
        mcp_client, "cancel_order", {"access_token": token, "order_id": ord2["id"]}
    )
    assert second["ok"] is False
    assert second["error"] == "already_cancelled"


@pytest.mark.asyncio
async def test_get_menu_respect_profile_filters_restricted_dishes(
    mcp_client: _InProcessMCP, api_http: httpx.AsyncClient
):
    token = await _mint_token(api_http, diet="veg", allergens=["peanuts"])
    data = await _call(
        mcp_client,
        "get_menu",
        {
            "access_token": token,
            "restaurant_id": OPEN_RESTAURANT,
            "respect_profile": True,
        },
    )
    assert data["ok"] is True
    dish_ids = {d["id"] for d in data["dishes"]}
    assert VEG_DISH in dish_ids
    assert NONVEG_DISH not in dish_ids
    assert PEANUT_DISH not in dish_ids


@pytest.mark.asyncio
async def test_invalid_inputs_and_empty_cart_preview(
    mcp_client: _InProcessMCP, api_http: httpx.AsyncClient
):
    token = await _mint_token(api_http)

    empty_prev = await _call(mcp_client, "preview_order", {"access_token": token})
    assert empty_prev["ok"] is False
    assert empty_prev["error"] == "empty_cart"

    bad_qty = await _call(
        mcp_client,
        "add_to_cart",
        {"access_token": token, "dish_id": VEG_DISH, "quantity": 0},
    )
    assert bad_qty["ok"] is False
    assert bad_qty["status_code"] == 422

    bad_dish = await _call(
        mcp_client,
        "add_to_cart",
        {"access_token": token, "dish_id": "D9999", "quantity": 1},
    )
    assert bad_dish["ok"] is False
    assert bad_dish["status_code"] == 404

    bad_rating = await _call(
        mcp_client,
        "search_restaurants",
        {"access_token": token, "min_rating": 6.0},
    )
    assert bad_rating["ok"] is False
    assert bad_rating["status_code"] == 422


@pytest.mark.asyncio
async def test_streamable_http_endpoint_and_bearer_header(api_http: httpx.AsyncClient):
    set_commerce_client(CommerceClient(base_url="http://test", client=api_http))
    token = await _mint_token(api_http, diet="veg", allergens=["peanut"])
    http_app = create_app()

    try:
        async with http_app.router.lifespan_context(http_app):
            transport = httpx.ASGITransport(app=http_app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://127.0.0.1:8001"
            ) as client:
                mcp_headers = {
                    "Accept": "application/json, text/event-stream",
                    "Content-Type": "application/json",
                }

                # 1. initialize
                init = await client.post(
                    "/mcp",
                    headers=mcp_headers,
                    json={
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "initialize",
                        "params": {
                            "protocolVersion": "2025-03-26",
                            "capabilities": {},
                            "clientInfo": {"name": "pytest", "version": "1.0"},
                        },
                    },
                )
                assert init.status_code == 200, init.text
                assert init.json()["result"]["serverInfo"]["name"] == "Twiggy"

                # 2. tools/list
                listed = await client.post(
                    "/mcp",
                    headers=mcp_headers,
                    json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
                )
                assert listed.status_code == 200
                names = sorted(t["name"] for t in listed.json()["result"]["tools"])
                assert names == sorted(TOOL_NAMES)

                # 3. tools/call without bearer header or access_token -> unauthorized
                no_auth = await client.post(
                    "/mcp",
                    headers=mcp_headers,
                    json={
                        "jsonrpc": "2.0",
                        "id": 3,
                        "method": "tools/call",
                        "params": {"name": "view_cart", "arguments": {}},
                    },
                )
                assert no_auth.status_code == 200
                sc_no_auth = no_auth.json()["result"]["structuredContent"]
                assert sc_no_auth["ok"] is False
                assert sc_no_auth["error"] == "unauthorized"

                # 4. tools/call with invalid bearer header -> 401
                bad_auth = await client.post(
                    "/mcp",
                    headers={**mcp_headers, "Authorization": "Bearer invalid-token"},
                    json={
                        "jsonrpc": "2.0",
                        "id": 4,
                        "method": "tools/call",
                        "params": {"name": "view_cart", "arguments": {}},
                    },
                )
                assert bad_auth.status_code == 200
                sc_bad = bad_auth.json()["result"]["structuredContent"]
                assert sc_bad["ok"] is False
                assert sc_bad["status_code"] == 401

                # 5. tools/call using Authorization: Bearer header (no access_token arg)
                auth_headers = {**mcp_headers, "Authorization": f"Bearer {token}"}
                add = await client.post(
                    "/mcp",
                    headers=auth_headers,
                    json={
                        "jsonrpc": "2.0",
                        "id": 5,
                        "method": "tools/call",
                        "params": {
                            "name": "add_to_cart",
                            "arguments": {"dish_id": VEG_DISH, "quantity": 1},
                        },
                    },
                )
                assert add.status_code == 200
                sc_add = add.json()["result"]["structuredContent"]
                assert sc_add["ok"] is True
                assert sc_add["item_count"] == 1
                assert sc_add["subtotal"] == 343

                cart = await client.post(
                    "/mcp",
                    headers=auth_headers,
                    json={
                        "jsonrpc": "2.0",
                        "id": 6,
                        "method": "tools/call",
                        "params": {"name": "view_cart", "arguments": {}},
                    },
                )
                assert cart.status_code == 200
                sc_cart = cart.json()["result"]["structuredContent"]
                assert sc_cart["ok"] is True
                assert len(sc_cart["items"]) == 1
    finally:
        set_commerce_client(CommerceClient())
