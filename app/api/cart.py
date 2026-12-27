"""Cart APIs."""

from __future__ import annotations

from fastapi import APIRouter

from app.deps import CurrentUser, DbSession
from app.schemas.cart import CartItemCreate, CartItemUpdate, CartOut
from app.services import cart as cart_service

router = APIRouter(prefix="/api/cart", tags=["cart"])


@router.get("", response_model=CartOut)
def view_cart(db: DbSession, user: CurrentUser) -> CartOut:
    return cart_service.get_cart(db, user)


@router.post("/items", response_model=CartOut)
def add_item(payload: CartItemCreate, db: DbSession, user: CurrentUser) -> CartOut:
    return cart_service.add_to_cart(db, user, payload.dish_id, payload.quantity)


@router.patch("/items/{dish_id}", response_model=CartOut)
def update_item(
    dish_id: str,
    payload: CartItemUpdate,
    db: DbSession,
    user: CurrentUser,
) -> CartOut:
    return cart_service.update_cart_item(db, user, dish_id, payload.quantity)


@router.delete("/items/{dish_id}", response_model=CartOut)
def remove_item(dish_id: str, db: DbSession, user: CurrentUser) -> CartOut:
    return cart_service.remove_from_cart(db, user, dish_id)
