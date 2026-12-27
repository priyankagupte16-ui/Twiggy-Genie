from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field, StrictBool


class OrderLineOut(BaseModel):
    dish_id: str
    restaurant_id: str
    name: str
    unit_price: int
    quantity: int
    line_total: int
    prep_minutes: int


class OrderPreviewOut(BaseModel):
    confirmation_id: str
    items: list[OrderLineOut]
    item_count: int
    total: int
    delivery_eta_minutes: int
    restaurant_ids: list[str]
    requires_high_value_confirm: bool
    high_value_threshold: int = 2000
    message: str


class OrderPlaceRequest(BaseModel):
    confirmation_id: str
    high_value_confirmed: StrictBool = False


class OrderOut(BaseModel):
    id: str
    status: str
    total: int
    delivery_eta_minutes: int
    restaurant_ids: list[str]
    confirmation_id: str
    items: list[OrderLineOut]
    created_at: datetime
    updated_at: datetime
    cancelled_at: Optional[datetime] = None


class OrderCancelResponse(BaseModel):
    id: str
    status: str
    message: str


class OrderSimulateResponse(BaseModel):
    id: str
    previous_status: str
    status: str
    message: str
