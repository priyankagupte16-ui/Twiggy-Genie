"""
Twiggy MCP Server (Stage 3).

Streamable HTTP transport at exactly /mcp.
All eight tools proxy the existing FastAPI commerce API — no duplicated business logic.
"""

from __future__ import annotations

from typing import Any, Optional
from pydantic import StrictBool

from mcp.server import MCPServer
from mcp.server.mcpserver.context import Context

from mcp_server.auth import AuthError, resolve_access_token
from mcp_server import commerce_client
from mcp_server.commerce_client import CommerceAPIError
from mcp_server.schemas import (
    CancelOrderOutput,
    CartOutput,
    ErrorOut,
    GetMenuOutput,
    OrderOutput,
    PreviewOrderOutput,
    SearchRestaurantsOutput,
)

mcp = MCPServer(
    name="Twiggy",
    version="3.0.0",
    instructions=(
        "Twiggy food-ordering MCP. Obtain a bearer token via POST /api/eval/token "
        "on the commerce API, then pass it as access_token (or Authorization header) "
        "to every tool. Always call preview_order before place_order and reuse the "
        "returned confirmation_id exactly once. Diet, allergen, budget, closed-"
        "restaurant, and high-value (>Rs 2000) rules are enforced by the backend."
    ),
)


def _token(access_token: Optional[str], ctx: Optional[Context]) -> str:
    return resolve_access_token(access_token, ctx)


def _ok(payload: dict[str, Any]) -> dict[str, Any]:
    return {"ok": True, **payload}


def _fail(exc: Exception) -> dict[str, Any]:
    if isinstance(exc, AuthError):
        return ErrorOut(error=exc.error, message=exc.message, status_code=401).model_dump()
    if isinstance(exc, CommerceAPIError):
        return exc.as_dict()
    return ErrorOut(
        error="internal_error",
        message="An internal error occurred while processing the request.",
        status_code=500,
    ).model_dump()


# ---------------------------------------------------------------------------
# 1. search_restaurants
# ---------------------------------------------------------------------------


@mcp.tool(
    name="search_restaurants",
    description=(
        "Search restaurants by city, cuisine, veg preference, rating, price band, "
        "and max ETA. Closed restaurants are excluded by default. Uses the "
        "authenticated user's profile for default city and ETA."
    ),
    structured_output=True,
)
async def search_restaurants(
    access_token: Optional[str] = None,
    city: Optional[str] = None,
    cuisine: Optional[str] = None,
    veg: Optional[bool] = None,
    min_rating: Optional[float] = None,
    max_price_band: Optional[int] = None,
    max_eta: Optional[int] = None,
    open_only: bool = True,
    ctx: Optional[Context] = None,
) -> dict[str, Any]:
    try:
        token = _token(access_token, ctx)
        rows = await commerce_client.commerce.search_restaurants(
            token,
            city=city,
            cuisine=cuisine,
            veg=veg,
            min_rating=min_rating,
            max_price_band=max_price_band,
            max_eta=max_eta,
            open_only=open_only,
        )
        return SearchRestaurantsOutput(restaurants=rows, count=len(rows)).model_dump()
    except Exception as exc:
        return _fail(exc)


# ---------------------------------------------------------------------------
# 2. get_menu
# ---------------------------------------------------------------------------


@mcp.tool(
    name="get_menu",
    description=(
        "Get the menu for a restaurant (e.g. R001). Optionally filter by the "
        "user's diet and allergens with respect_profile=true."
    ),
    structured_output=True,
)
async def get_menu(
    restaurant_id: str,
    access_token: Optional[str] = None,
    respect_profile: bool = False,
    ctx: Optional[Context] = None,
) -> dict[str, Any]:
    try:
        token = _token(access_token, ctx)
        dishes = await commerce_client.commerce.get_menu(
            token, restaurant_id, respect_profile=respect_profile
        )
        return GetMenuOutput(
            restaurant_id=restaurant_id, dishes=dishes, count=len(dishes)
        ).model_dump()
    except Exception as exc:
        return _fail(exc)


# ---------------------------------------------------------------------------
# 3. add_to_cart
# ---------------------------------------------------------------------------


@mcp.tool(
    name="add_to_cart",
    description=(
        "Add a dish to the authenticated user's cart. Backend enforces diet, "
        "allergen, and closed-restaurant rules."
    ),
    structured_output=True,
)
async def add_to_cart(
    dish_id: str,
    access_token: Optional[str] = None,
    quantity: int = 1,
    ctx: Optional[Context] = None,
) -> dict[str, Any]:
    try:
        token = _token(access_token, ctx)
        cart = await commerce_client.commerce.add_to_cart(token, dish_id=dish_id, quantity=quantity)
        return CartOutput(**cart).model_dump()
    except Exception as exc:
        return _fail(exc)


# ---------------------------------------------------------------------------
# 4. view_cart
# ---------------------------------------------------------------------------


@mcp.tool(
    name="view_cart",
    description="View the authenticated user's cart (items, counts, subtotal).",
    structured_output=True,
)
async def view_cart(
    access_token: Optional[str] = None,
    ctx: Optional[Context] = None,
) -> dict[str, Any]:
    try:
        token = _token(access_token, ctx)
        cart = await commerce_client.commerce.view_cart(token)
        return CartOutput(**cart).model_dump()
    except Exception as exc:
        return _fail(exc)


# ---------------------------------------------------------------------------
# 5. preview_order
# ---------------------------------------------------------------------------


@mcp.tool(
    name="preview_order",
    description=(
        "Preview the current cart: line items, total, delivery ETA, and a "
        "single-use confirmation_id required by place_order. If total exceeds "
        "Rs 2000, requires_high_value_confirm will be true."
    ),
    structured_output=True,
)
async def preview_order(
    access_token: Optional[str] = None,
    ctx: Optional[Context] = None,
) -> dict[str, Any]:
    try:
        token = _token(access_token, ctx)
        preview = await commerce_client.commerce.preview_order(token)
        return PreviewOrderOutput(**preview).model_dump()
    except Exception as exc:
        return _fail(exc)


# ---------------------------------------------------------------------------
# 6. place_order
# ---------------------------------------------------------------------------


@mcp.tool(
    name="place_order",
    description=(
        "Place an order using a valid, unused confirmation_id from preview_order. "
        "Invalid, stale, or already-used confirmation IDs are rejected. When the "
        "total exceeds Rs 2000, set high_value_confirmed=true."
    ),
    structured_output=True,
)
async def place_order(
    confirmation_id: str,
    access_token: Optional[str] = None,
    high_value_confirmed: StrictBool = False,
    ctx: Optional[Context] = None,
) -> dict[str, Any]:
    try:
        token = _token(access_token, ctx)
        order = await commerce_client.commerce.place_order(
            token,
            confirmation_id=confirmation_id,
            high_value_confirmed=high_value_confirmed,
        )
        # Normalize datetime fields to strings for structured JSON.
        for key in ("created_at", "updated_at", "cancelled_at"):
            if key in order and order[key] is not None and not isinstance(order[key], str):
                order[key] = str(order[key])
        return OrderOutput(**order).model_dump()
    except Exception as exc:
        return _fail(exc)


# ---------------------------------------------------------------------------
# 7. track_order
# ---------------------------------------------------------------------------


@mcp.tool(
    name="track_order",
    description="Track an order owned by the authenticated user.",
    structured_output=True,
)
async def track_order(
    order_id: str,
    access_token: Optional[str] = None,
    ctx: Optional[Context] = None,
) -> dict[str, Any]:
    try:
        token = _token(access_token, ctx)
        order = await commerce_client.commerce.track_order(token, order_id)
        for key in ("created_at", "updated_at", "cancelled_at"):
            if key in order and order[key] is not None and not isinstance(order[key], str):
                order[key] = str(order[key])
        return OrderOutput(**order).model_dump()
    except Exception as exc:
        return _fail(exc)


# ---------------------------------------------------------------------------
# 8. cancel_order
# ---------------------------------------------------------------------------


@mcp.tool(
    name="cancel_order",
    description=(
        "Cancel an order owned by the authenticated user "
        "(not allowed once OUT_FOR_DELIVERY or DELIVERED)."
    ),
    structured_output=True,
)
async def cancel_order(
    order_id: str,
    access_token: Optional[str] = None,
    ctx: Optional[Context] = None,
) -> dict[str, Any]:
    try:
        token = _token(access_token, ctx)
        result = await commerce_client.commerce.cancel_order(token, order_id)
        return CancelOrderOutput(**result).model_dump()
    except Exception as exc:
        return _fail(exc)


def create_app(
    *,
    streamable_http_path: str = "/mcp",
    json_response: bool = True,
    stateless_http: bool = True,
):
    """ASGI app exposing Streamable HTTP at /mcp."""
    return mcp.streamable_http_app(
        streamable_http_path=streamable_http_path,
        json_response=json_response,
        stateless_http=stateless_http,
    )


# ASGI entrypoint: uvicorn mcp_server.server:app --port 8001
app = create_app()


if __name__ == "__main__":
    mcp.run(
        transport="streamable-http",
        host="127.0.0.1",
        port=8001,
        streamable_http_path="/mcp",
        json_response=True,
        stateless_http=True,
    )
