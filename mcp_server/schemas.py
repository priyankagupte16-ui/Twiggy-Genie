"""Typed input/output schemas for Twiggy MCP tools."""

from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


class ErrorOut(BaseModel):
    ok: Literal[False] = False
    error: str
    message: str
    status_code: Optional[int] = None
    details: Optional[Any] = None


class OkMixin(BaseModel):
    ok: Literal[True] = True


# ---- search_restaurants ----

class SearchRestaurantsInput(BaseModel):
    access_token: str = Field(description="Bearer token from POST /api/eval/token")
    city: Optional[str] = Field(default=None, description="City filter (defaults to user profile city)")
    cuisine: Optional[str] = Field(default=None, description="Cuisine filter, e.g. South Indian")
    veg: Optional[bool] = Field(default=None, description="Prefer veg-compatible restaurants")
    min_rating: Optional[float] = Field(default=None, ge=0, le=5)
    max_price_band: Optional[int] = Field(default=None, ge=1, le=4)
    max_eta: Optional[int] = Field(default=None, ge=1, description="Max ETA minutes")
    open_only: bool = Field(default=True, description="Only open restaurants (default true)")


class SearchRestaurantsOutput(OkMixin):
    restaurants: list[dict[str, Any]]
    count: int


# ---- get_menu ----

class GetMenuInput(BaseModel):
    access_token: str
    restaurant_id: str = Field(description="Restaurant id, e.g. R001")
    respect_profile: bool = Field(
        default=False,
        description="If true, filter menu by the user's diet and allergens",
    )


class GetMenuOutput(OkMixin):
    restaurant_id: str
    dishes: list[dict[str, Any]]
    count: int


# ---- add_to_cart ----

class AddToCartInput(BaseModel):
    access_token: str
    dish_id: str = Field(description="Dish id, e.g. D0001")
    quantity: int = Field(default=1, ge=1, le=50)


class CartOutput(OkMixin):
    items: list[dict[str, Any]]
    item_count: int
    subtotal: int


# ---- view_cart ----

class ViewCartInput(BaseModel):
    access_token: str


# ---- preview_order ----

class PreviewOrderInput(BaseModel):
    access_token: str


class PreviewOrderOutput(OkMixin):
    confirmation_id: str = Field(
        description="Single-use confirmation id required by place_order"
    )
    items: list[dict[str, Any]]
    item_count: int
    total: int
    delivery_eta_minutes: int
    restaurant_ids: list[str]
    requires_high_value_confirm: bool
    high_value_threshold: int = 2000
    message: str


# ---- place_order ----

class PlaceOrderInput(BaseModel):
    access_token: str
    confirmation_id: str = Field(
        description="Fresh, unused confirmation_id from preview_order"
    )
    high_value_confirmed: bool = Field(
        default=False,
        description="Required true when order total exceeds Rs 2000",
    )


class OrderOutput(OkMixin):
    id: str
    status: str
    total: int
    delivery_eta_minutes: int
    restaurant_ids: list[str]
    confirmation_id: str
    items: list[dict[str, Any]]
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    cancelled_at: Optional[str] = None


# ---- track_order ----

class TrackOrderInput(BaseModel):
    access_token: str
    order_id: str


# ---- cancel_order ----

class CancelOrderInput(BaseModel):
    access_token: str
    order_id: str


class CancelOrderOutput(OkMixin):
    id: str
    status: str
    message: str
