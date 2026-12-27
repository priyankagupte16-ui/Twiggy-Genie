from __future__ import annotations

from pydantic import BaseModel, Field

from app.schemas.restaurants import DishOut


class CartItemCreate(BaseModel):
    dish_id: str
    quantity: int = Field(default=1, ge=1, le=50)


class CartItemUpdate(BaseModel):
    quantity: int = Field(ge=1, le=50)


class CartItemOut(BaseModel):
    dish_id: str
    quantity: int
    unit_price: int
    line_total: int
    dish: DishOut


class CartOut(BaseModel):
    items: list[CartItemOut]
    item_count: int
    subtotal: int
