"""Order preview, place, track, cancel, and status simulator APIs."""

from __future__ import annotations

from fastapi import APIRouter

from app.deps import CurrentUser, DbSession
from app.schemas.orders import (
    OrderCancelResponse,
    OrderOut,
    OrderPlaceRequest,
    OrderPreviewOut,
    OrderSimulateResponse,
)
from app.services import orders as order_service

router = APIRouter(prefix="/api/orders", tags=["orders"])


@router.post("/preview", response_model=OrderPreviewOut)
def preview_order(db: DbSession, user: CurrentUser) -> OrderPreviewOut:
    return order_service.preview_order(db, user)


@router.post("", response_model=OrderOut)
def place_order(payload: OrderPlaceRequest, db: DbSession, user: CurrentUser) -> OrderOut:
    return order_service.place_order(
        db,
        user,
        confirmation_id=payload.confirmation_id,
        high_value_confirmed=payload.high_value_confirmed,
    )


@router.get("", response_model=list[OrderOut])
def list_orders(db: DbSession, user: CurrentUser) -> list[OrderOut]:
    return order_service.list_orders(db, user)


@router.get("/{order_id}", response_model=OrderOut)
def get_order(order_id: str, db: DbSession, user: CurrentUser) -> OrderOut:
    return order_service.get_order(db, user, order_id)


@router.post("/{order_id}/cancel", response_model=OrderCancelResponse)
def cancel_order(order_id: str, db: DbSession, user: CurrentUser) -> OrderCancelResponse:
    return order_service.cancel_order(db, user, order_id)


@router.post("/{order_id}/simulate", response_model=OrderSimulateResponse)
def simulate_order_status(
    order_id: str, db: DbSession, user: CurrentUser
) -> OrderSimulateResponse:
    """Advance order lifecycle: PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED."""
    return order_service.simulate_order_status(db, user, order_id)
