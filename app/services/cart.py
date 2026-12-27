"""Cart business logic."""

from __future__ import annotations

from sqlalchemy.orm import Session, joinedload

from app.db.models import CartItem, Dish, Restaurant, User
from app.schemas.cart import CartItemOut, CartOut
from app.schemas.restaurants import DishOut
from app.services.rules import assert_dish_allowed_for_user, assert_restaurant_open


def _load_cart_items(db: Session, user_id: str) -> list[CartItem]:
    return (
        db.query(CartItem)
        .options(joinedload(CartItem.dish).joinedload(Dish.restaurant))
        .filter(CartItem.user_id == user_id)
        .order_by(CartItem.id)
        .all()
    )


def serialize_cart(items: list[CartItem]) -> CartOut:
    out_items: list[CartItemOut] = []
    subtotal = 0
    count = 0
    for item in items:
        line = item.quantity * item.dish.price
        subtotal += line
        count += item.quantity
        out_items.append(
            CartItemOut(
                dish_id=item.dish_id,
                quantity=item.quantity,
                unit_price=item.dish.price,
                line_total=line,
                dish=DishOut.model_validate(item.dish),
            )
        )
    return CartOut(items=out_items, item_count=count, subtotal=subtotal)


def get_cart(db: Session, user: User) -> CartOut:
    return serialize_cart(_load_cart_items(db, user.id))


def add_to_cart(db: Session, user: User, dish_id: str, quantity: int) -> CartOut:
    dish = (
        db.query(Dish)
        .options(joinedload(Dish.restaurant))
        .filter(Dish.id == dish_id)
        .one_or_none()
    )
    if dish is None:
        from fastapi import HTTPException, status

        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "not_found", "message": f"Dish {dish_id} not found."},
        )

    restaurant: Restaurant = dish.restaurant
    assert_restaurant_open(restaurant)
    assert_dish_allowed_for_user(dish, user)

    existing = (
        db.query(CartItem)
        .filter(CartItem.user_id == user.id, CartItem.dish_id == dish_id)
        .one_or_none()
    )
    if existing:
        existing.quantity += quantity
    else:
        db.add(CartItem(user_id=user.id, dish_id=dish_id, quantity=quantity))
    db.commit()
    return get_cart(db, user)


def update_cart_item(db: Session, user: User, dish_id: str, quantity: int) -> CartOut:
    item = (
        db.query(CartItem)
        .options(joinedload(CartItem.dish).joinedload(Dish.restaurant))
        .filter(CartItem.user_id == user.id, CartItem.dish_id == dish_id)
        .one_or_none()
    )
    if item is None:
        from fastapi import HTTPException, status

        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "error": "not_found",
                "message": f"Dish {dish_id} is not in your cart.",
            },
        )

    assert_restaurant_open(item.dish.restaurant)
    assert_dish_allowed_for_user(item.dish, user)
    item.quantity = quantity
    db.commit()
    return get_cart(db, user)


def remove_from_cart(db: Session, user: User, dish_id: str) -> CartOut:
    item = (
        db.query(CartItem)
        .filter(CartItem.user_id == user.id, CartItem.dish_id == dish_id)
        .one_or_none()
    )
    if item is None:
        from fastapi import HTTPException, status

        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "error": "not_found",
                "message": f"Dish {dish_id} is not in your cart.",
            },
        )
    db.delete(item)
    db.commit()
    return get_cart(db, user)


def clear_cart(db: Session, user: User, *, commit: bool = True) -> None:
    db.query(CartItem).filter(CartItem.user_id == user.id).delete()
    if commit:
        db.commit()
