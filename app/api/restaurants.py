"""Restaurant search, details, and menu APIs."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Query

from app.deps import CurrentUser, DbSession
from app.schemas.restaurants import DishOut, RestaurantOut, RestaurantSearchOut
from app.services import restaurants as restaurant_service

router = APIRouter(prefix="/api/restaurants", tags=["restaurants"])


@router.get("", response_model=list[RestaurantSearchOut])
def search_restaurants(
    db: DbSession,
    user: CurrentUser,
    city: Optional[str] = Query(default=None),
    cuisine: Optional[str] = Query(default=None),
    veg: Optional[bool] = Query(default=None, description="Prefer veg-compatible restaurants"),
    min_rating: Optional[float] = Query(default=None, ge=0, le=5),
    max_price_band: Optional[int] = Query(default=None, ge=1, le=4),
    max_eta: Optional[int] = Query(default=None, ge=1, description="Max ETA in minutes"),
    open_only: bool = Query(default=True),
) -> list[RestaurantSearchOut]:
    return restaurant_service.search_restaurants(
        db=db,
        user=user,
        city=city,
        cuisine=cuisine,
        veg_only=veg,
        min_rating=min_rating,
        max_price_band=max_price_band,
        max_eta=max_eta,
        open_only=open_only,
    )


@router.get("/{restaurant_id}", response_model=RestaurantOut)
def get_restaurant(restaurant_id: str, db: DbSession, user: CurrentUser) -> RestaurantOut:
    return restaurant_service.get_restaurant(db, restaurant_id)


@router.get("/{restaurant_id}/menu", response_model=list[DishOut])
def get_menu(
    restaurant_id: str,
    db: DbSession,
    user: CurrentUser,
    respect_profile: bool = Query(
        default=False,
        description="If true, filter menu by the user's diet and allergens",
    ),
) -> list[DishOut]:
    return restaurant_service.get_menu(
        db, restaurant_id, user=user, respect_profile=respect_profile
    )
