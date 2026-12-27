"""
Thin frontend service layer wrapping Stage 2/3/4 clients.

No business logic is duplicated here:
- Auth tokens come from Stage 2 POST /api/eval/token.
- Cart, preview, place, track, and cancel go through Stage 3 MCP at /mcp.
- Chat goes through Stage 4 TwiggyAgent.
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Coroutine, TypeVar

import httpx

from agent.config import AgentConfig
from agent.errors import MCPClientError
from agent.llm import GroqClient, LLMClient
from agent.mcp_client import TwiggyMCPClient
from agent.orchestrator import TwiggyAgent
from agent.schemas import AgentTurnResult, UserProfile

T = TypeVar("T")

DIET_OPTIONS: dict[str, str] = {
    "Vegetarian": "veg",
    "Non-Veg": "nonveg",
    "Eggetarian": "eggetarian",
    "Jain": "jain",
}

ALLERGEN_OPTIONS: list[str] = [
    "dairy",
    "egg",
    "gluten",
    "peanut",
    "shellfish",
    "soy",
    "tree_nut",
]

CITY_OPTIONS: list[str] = [
    "Bengaluru",
    "Mumbai",
    "Delhi",
    "Hyderabad",
    "Chennai",
    "Pune",
]


def run_async(coro: Coroutine[Any, Any, T]) -> T:
    """Run an async coroutine safely from Streamlit's synchronous script thread."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


async def check_api_health(api_base_url: str, timeout: float = 2.5) -> tuple[bool, str]:
    url = f"{api_base_url.rstrip('/')}/health"
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.get(url)
            if resp.status_code == 200:
                return True, "Connected"
            return False, f"HTTP {resp.status_code}"
    except Exception as exc:
        return False, f"Unavailable ({exc})"


async def check_mcp_health(mcp_url: str, timeout: float = 2.5) -> tuple[bool, str]:
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(
                mcp_url,
                headers={
                    "Accept": "application/json, text/event-stream",
                    "Content-Type": "application/json",
                },
                json={
                    "jsonrpc": "2.0",
                    "id": 0,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-03-26",
                        "capabilities": {},
                        "clientInfo": {"name": "twiggy-frontend-health", "version": "1.0"},
                    },
                },
            )
            if resp.status_code == 200:
                info = resp.json().get("result", {}).get("serverInfo", {})
                return True, f"Connected ({info.get('name', 'MCP')} {info.get('version', '')})".strip()
            return False, f"HTTP {resp.status_code}"
    except Exception as exc:
        return False, f"Unavailable ({exc})"


async def create_user_session(
    api_base_url: str,
    profile: UserProfile,
    *,
    timeout: float = 10.0,
) -> dict[str, Any]:
    """Mint a real user session & bearer token via Stage 2 POST /api/eval/token."""
    payload: dict[str, Any] = {
        "diet": profile.diet,
        "allergens": profile.allergens,
        "city": profile.city,
    }
    if profile.budget is not None and profile.budget > 0:
        payload["budget"] = profile.budget

    url = f"{api_base_url.rstrip('/')}/api/eval/token"
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(url, json=payload)
            if resp.status_code >= 400:
                raise RuntimeError(
                    f"API rejected profile creation ({resp.status_code}): {resp.text}"
                )
            return resp.json()
    except httpx.HTTPError as exc:
        raise RuntimeError(
            f"Could not reach Commerce API at {url}: {exc}"
        ) from exc


async def update_user_profile(api_base_url: str, token: str, profile: UserProfile) -> None:
    """Update the current identity without creating a new order owner."""
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.patch(
            f"{api_base_url.rstrip('/')}/api/eval/profile",
            headers={"Authorization": f"Bearer {token}"},
            json=profile.model_dump(exclude_none=True),
        )
        if response.is_error:
            raise RuntimeError(f"Could not update your profile (HTTP {response.status_code}).")


async def fetch_my_orders(api_base_url: str, token: str) -> list[dict]:
    """List only orders owned by the current authenticated session."""
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.get(
            f"{api_base_url.rstrip('/')}/api/orders",
            headers={"Authorization": f"Bearer {token}"},
        )
        if response.is_error:
            raise RuntimeError(f"Could not load your orders (HTTP {response.status_code}).")
        return response.json()


def build_agent(
    config: AgentConfig,
    profile: UserProfile,
    access_token: str,
    *,
    llm: LLMClient | None = None,
    mcp_client: TwiggyMCPClient | None = None,
) -> TwiggyAgent:
    """Instantiate TwiggyAgent wired to the existing MCP server and Groq client."""
    resolved_llm = llm or GroqClient(
        api_key=config.groq_api_key,
        model=config.groq_model,
        base_url=config.groq_base_url,
        timeout_seconds=config.groq_timeout_seconds,
    )
    resolved_mcp = mcp_client or TwiggyMCPClient(
        mcp_url=config.mcp_url,
        access_token=access_token,
        timeout_seconds=config.mcp_timeout_seconds,
    )
    return TwiggyAgent(
        llm=resolved_llm,
        mcp_client=resolved_mcp,
        profile=profile,
        max_tool_iterations=config.max_tool_iterations,
    )


async def fetch_cart(mcp_client: TwiggyMCPClient) -> dict[str, Any]:
    result, _ = await mcp_client.call_tool("view_cart", {})
    return result


async def request_order_preview(mcp_client: TwiggyMCPClient) -> dict[str, Any]:
    result, _ = await mcp_client.call_tool("preview_order", {})
    return result


async def confirm_and_place_order(
    mcp_client: TwiggyMCPClient,
    confirmation_id: str,
    *,
    high_value_confirmed: bool = False,
) -> dict[str, Any]:
    result, _ = await mcp_client.call_tool(
        "place_order",
        {
            "confirmation_id": confirmation_id,
            "high_value_confirmed": high_value_confirmed,
        },
    )
    return result


async def track_order_by_id(
    mcp_client: TwiggyMCPClient, order_id: str
) -> dict[str, Any]:
    result, _ = await mcp_client.call_tool("track_order", {"order_id": order_id})
    return result


async def cancel_order_by_id(
    mcp_client: TwiggyMCPClient, order_id: str
) -> dict[str, Any]:
    result, _ = await mcp_client.call_tool("cancel_order", {"order_id": order_id})
    return result


def sync_ui_state_from_turn(
    state: dict[str, Any],
    turn: AgentTurnResult,
) -> None:
    """
    Update UI panel caches strictly from real MCP tool outputs produced during a turn.
    Never invents or modifies data.
    """
    for tc in turn.tool_calls:
        if tc.blocked or not tc.ok:
            continue
        res = tc.result
        if tc.name in ("add_to_cart", "view_cart"):
            state["cart"] = {
                "items": list(res.get("items") or []),
                "item_count": int(res.get("item_count") or 0),
                "subtotal": int(res.get("subtotal") or 0),
            }
            if tc.name == "add_to_cart":
                # Cart changed — clear stale preview in UI as well.
                state["pending_preview"] = None
        elif tc.name == "preview_order":
            state["pending_preview"] = dict(res)
        elif tc.name == "place_order":
            state["pending_preview"] = None
            state["cart"] = {"items": [], "item_count": 0, "subtotal": 0}
            order_id = res.get("id")
            if order_id:
                orders = state.setdefault("orders", {})
                orders[order_id] = dict(res)
                state["active_order_id"] = order_id
        elif tc.name == "track_order":
            order_id = res.get("id")
            if order_id:
                orders = state.setdefault("orders", {})
                orders[order_id] = dict(res)
                state["active_order_id"] = order_id
        elif tc.name == "cancel_order":
            order_id = res.get("id")
            if order_id:
                orders = state.setdefault("orders", {})
                existing = dict(orders.get(order_id) or {})
                existing.update(res)
                orders[order_id] = existing
                state["active_order_id"] = order_id


def safe_mcp_error(exc: Exception) -> dict[str, Any]:
    if isinstance(exc, MCPClientError):
        return exc.as_dict()
    return {"ok": False, "error": "mcp_error", "message": str(exc)}
