"""Order preview, placement, tracking, cancellation, and status simulation."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, status
from sqlalchemy.orm import Session, joinedload

from app.db.models import (
    ORDER_STATUS_FLOW,
    CartItem,
    Dish,
    Order,
    OrderConfirmation,
    OrderItem,
    OrderStatus,
    User,
)
from app.schemas.orders import (
    OrderCancelResponse,
    OrderLineOut,
    OrderOut,
    OrderPreviewOut,
    OrderSimulateResponse,
)
from app.services.cart import clear_cart
from app.services.geo import delivery_eta_minutes
from app.services.rules import (
    HIGH_VALUE_THRESHOLD,
    assert_dish_allowed_for_user,
    assert_restaurant_open,
    assert_user_owns,
    cart_fingerprint,
)


def _cart_lines(db: Session, user: User) -> list[CartItem]:
    items = (
        db.query(CartItem)
        .options(joinedload(CartItem.dish).joinedload(Dish.restaurant))
        .filter(CartItem.user_id == user.id)
        .order_by(CartItem.id)
        .all()
    )
    if not items:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"error": "empty_cart", "message": "Cart is empty."},
        )
    return items


CONFIRMATION_TTL_SECONDS = 900  # 15 minutes


def _is_confirmation_expired(created_at: datetime | None, now: datetime | None = None) -> bool:
    if created_at is None:
        return True
    current = now or datetime.now(timezone.utc)
    ts = created_at if created_at.tzinfo is not None else created_at.replace(tzinfo=timezone.utc)
    return (current - ts) > timedelta(seconds=CONFIRMATION_TTL_SECONDS)


def _validate_cart_for_checkout(items: list[CartItem], user: User) -> None:
    for item in items:
        if item.dish is None or item.dish.restaurant is None or item.dish.restaurant_id != item.dish.restaurant.id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error": "invalid_dish_restaurant",
                    "message": f"Dish {item.dish_id} has an invalid restaurant reference.",
                },
            )
        assert_restaurant_open(item.dish.restaurant)
        assert_dish_allowed_for_user(item.dish, user)


def _build_lines_and_eta(items: list[CartItem], user: User) -> tuple[list[OrderLineOut], int, int, list[str]]:
    lines: list[OrderLineOut] = []
    total = 0
    restaurant_ids: list[str] = []
    etas: list[int] = []

    for item in items:
        dish = item.dish
        restaurant = dish.restaurant
        line_total = dish.price * item.quantity
        total += line_total
        if restaurant.id not in restaurant_ids:
            restaurant_ids.append(restaurant.id)
        eta = delivery_eta_minutes(
            restaurant.lat,
            restaurant.lng,
            user.lat,
            user.lng,
            dish.prep_minutes,
        )
        etas.append(eta)
        lines.append(
            OrderLineOut(
                dish_id=dish.id,
                restaurant_id=restaurant.id,
                name=dish.name,
                unit_price=dish.price,
                quantity=item.quantity,
                line_total=line_total,
                prep_minutes=dish.prep_minutes,
            )
        )

    # Multi-restaurant carts: ETA is the max individual ETA.
    delivery_eta = max(etas) if etas else 0
    return lines, total, delivery_eta, restaurant_ids


def preview_order(db: Session, user: User) -> OrderPreviewOut:
    items = _cart_lines(db, user)
    _validate_cart_for_checkout(items, user)
    lines, total, eta, restaurant_ids = _build_lines_and_eta(items, user)

    fingerprint = cart_fingerprint([(i.dish_id, i.quantity) for i in items])
    requires_high = total > HIGH_VALUE_THRESHOLD

    confirmation = OrderConfirmation(
        id=str(uuid.uuid4()),
        user_id=user.id,
        cart_fingerprint=fingerprint,
        total=total,
        requires_high_value_confirm=requires_high,
        used=False,
    )
    db.add(confirmation)
    db.commit()

    if requires_high:
        message = (
            f"Order total is Rs {total}, which exceeds Rs {HIGH_VALUE_THRESHOLD}. "
            "Re-confirm with high_value_confirmed=true when placing the order."
        )
    else:
        message = "Preview ready. Place the order with this confirmation_id."

    return OrderPreviewOut(
        confirmation_id=confirmation.id,
        items=lines,
        item_count=sum(i.quantity for i in items),
        total=total,
        delivery_eta_minutes=eta,
        restaurant_ids=restaurant_ids,
        requires_high_value_confirm=requires_high,
        high_value_threshold=HIGH_VALUE_THRESHOLD,
        message=message,
    )


def place_order(
    db: Session,
    user: User,
    confirmation_id: str,
    high_value_confirmed: bool = False,
) -> OrderOut:
    cleaned_id = (confirmation_id or "").strip()
    confirmation = (
        db.query(OrderConfirmation)
        .filter(OrderConfirmation.id == cleaned_id)
        .one_or_none()
        if cleaned_id
        else None
    )
    if confirmation is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "invalid_confirmation",
                "message": "confirmation_id is invalid.",
            },
        )
    assert_user_owns(confirmation.user_id, user, "confirmation")

    if confirmation.used:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "confirmation_used",
                "message": "This confirmation_id has already been used.",
            },
        )

    if _is_confirmation_expired(confirmation.created_at):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "confirmation_expired",
                "message": (
                    "This confirmation_id has expired. Call preview_order again "
                    "for a fresh confirmation_id."
                ),
            },
        )

    items = _cart_lines(db, user)
    _validate_cart_for_checkout(items, user)
    lines, total, eta, restaurant_ids = _build_lines_and_eta(items, user)
    fingerprint = cart_fingerprint([(i.dish_id, i.quantity) for i in items])

    if confirmation.cart_fingerprint != fingerprint or confirmation.total != total:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "stale_confirmation",
                "message": (
                    "Cart changed since preview. Request a fresh confirmation "
                    "before placing the order."
                ),
            },
        )

    if total > HIGH_VALUE_THRESHOLD and high_value_confirmed is not True:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "high_value_confirmation_required",
                "message": (
                    f"Order total Rs {total} exceeds Rs {HIGH_VALUE_THRESHOLD}. "
                    "Set high_value_confirmed=true after fresh confirmation."
                ),
                "total": total,
                "threshold": HIGH_VALUE_THRESHOLD,
            },
        )

    # Atomic single-use claim prevents concurrent double-order race conditions.
    claimed = (
        db.query(OrderConfirmation)
        .filter(
            OrderConfirmation.id == confirmation.id,
            OrderConfirmation.user_id == user.id,
            OrderConfirmation.used.is_(False),
        )
        .update({"used": True}, synchronize_session=False)
    )
    if claimed != 1:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "confirmation_used",
                "message": "This confirmation_id has already been used.",
            },
        )

    order = Order(
        id=str(uuid.uuid4()),
        user_id=user.id,
        confirmation_id=confirmation.id,
        status=OrderStatus.PLACED.value,
        total=total,
        delivery_eta_minutes=eta,
        restaurant_ids=restaurant_ids,
    )
    db.add(order)
    for line in lines:
        db.add(
            OrderItem(
                order_id=order.id,
                dish_id=line.dish_id,
                restaurant_id=line.restaurant_id,
                name=line.name,
                unit_price=line.unit_price,
                quantity=line.quantity,
                line_total=line.line_total,
                prep_minutes=line.prep_minutes,
            )
        )

    clear_cart(db, user, commit=False)
    db.commit()
    db.refresh(order)
    return _serialize_order(db, order)


def get_order(db: Session, user: User, order_id: str) -> OrderOut:
    order = db.query(Order).filter(Order.id == order_id).one_or_none()
    if order is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "not_found", "message": f"Order {order_id} not found."},
        )
    assert_user_owns(order.user_id, user, "order")
    return _serialize_order(db, order)


def list_orders(db: Session, user: User) -> list[OrderOut]:
    orders = (
        db.query(Order)
        .filter(Order.user_id == user.id)
        .order_by(Order.created_at.desc())
        .all()
    )
    return [_serialize_order(db, o) for o in orders]


def cancel_order(db: Session, user: User, order_id: str) -> OrderCancelResponse:
    order = db.query(Order).filter(Order.id == order_id).one_or_none()
    if order is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "not_found", "message": f"Order {order_id} not found."},
        )
    assert_user_owns(order.user_id, user, "order")

    if order.status == OrderStatus.CANCELLED.value:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"error": "already_cancelled", "message": "Order is already cancelled."},
        )
    if order.status in (
        OrderStatus.OUT_FOR_DELIVERY.value,
        OrderStatus.DELIVERED.value,
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "not_cancellable",
                "message": f"Cannot cancel an order in status {order.status}.",
            },
        )

    order.status = OrderStatus.CANCELLED.value
    order.cancelled_at = datetime.now(timezone.utc)
    db.commit()
    return OrderCancelResponse(
        id=order.id,
        status=order.status,
        message="Order cancelled.",
    )


def simulate_order_status(db: Session, user: User, order_id: str) -> OrderSimulateResponse:
    """Advance the order one step along the lifecycle."""
    order = db.query(Order).filter(Order.id == order_id).one_or_none()
    if order is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "not_found", "message": f"Order {order_id} not found."},
        )
    assert_user_owns(order.user_id, user, "order")

    if order.status == OrderStatus.CANCELLED.value:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"error": "cancelled", "message": "Cancelled orders cannot be advanced."},
        )
    if order.status == OrderStatus.DELIVERED.value:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"error": "completed", "message": "Order is already DELIVERED."},
        )

    try:
        current = OrderStatus(order.status)
        idx = ORDER_STATUS_FLOW.index(current)
    except (ValueError, IndexError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"error": "invalid_status", "message": f"Unknown status {order.status}."},
        ) from exc

    if idx >= len(ORDER_STATUS_FLOW) - 1:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"error": "completed", "message": "Order is already DELIVERED."},
        )

    previous = order.status
    order.status = ORDER_STATUS_FLOW[idx + 1].value
    db.commit()
    return OrderSimulateResponse(
        id=order.id,
        previous_status=previous,
        status=order.status,
        message=f"Advanced from {previous} to {order.status}.",
    )


def _serialize_order(db: Session, order: Order) -> OrderOut:
    items = (
        db.query(OrderItem)
        .filter(OrderItem.order_id == order.id)
        .order_by(OrderItem.id)
        .all()
    )
    return OrderOut(
        id=order.id,
        status=order.status,
        total=order.total,
        delivery_eta_minutes=order.delivery_eta_minutes,
        restaurant_ids=order.restaurant_ids or [],
        confirmation_id=order.confirmation_id,
        items=[
            OrderLineOut(
                dish_id=i.dish_id,
                restaurant_id=i.restaurant_id,
                name=i.name,
                unit_price=i.unit_price,
                quantity=i.quantity,
                line_total=i.line_total,
                prep_minutes=i.prep_minutes,
            )
            for i in items
        ],
        created_at=order.created_at,
        updated_at=order.updated_at,
        cancelled_at=order.cancelled_at,
    )
