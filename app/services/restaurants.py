"""Restaurant search, details, and menu."""

from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.db.models import Dish, Restaurant, User
from app.schemas.restaurants import DishOut, RestaurantOut, RestaurantSearchOut
from app.services.geo import delivery_eta_minutes


def get_restaurant(db: Session, restaurant_id: str) -> RestaurantOut:
    restaurant = db.query(Restaurant).filter(Restaurant.id == restaurant_id).one_or_none()
    if restaurant is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "error": "not_found",
                "message": f"Restaurant {restaurant_id} not found.",
            },
        )
    return RestaurantOut.model_validate(restaurant)


def get_menu(
    db: Session,
    restaurant_id: str,
    user: User | None = None,
    respect_profile: bool = False,
) -> list[DishOut]:
    restaurant = db.query(Restaurant).filter(Restaurant.id == restaurant_id).one_or_none()
    if restaurant is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "error": "not_found",
                "message": f"Restaurant {restaurant_id} not found.",
            },
        )

    dishes = (
        db.query(Dish)
        .filter(Dish.restaurant_id == restaurant_id)
        .order_by(Dish.id)
        .all()
    )

    if respect_profile and user is not None:
        filtered = []
        for dish in dishes:
            if not dish.matches_diet(user.diet):
                continue
            if dish.conflicts_with_allergens(user.allergens or []):
                continue
            filtered.append(dish)
        dishes = filtered

    return [DishOut.model_validate(d) for d in dishes]


def search_restaurants(
    db: Session,
    user: User,
    city: str | None = None,
    cuisine: str | None = None,
    veg_only: bool | None = None,
    min_rating: float | None = None,
    max_price_band: int | None = None,
    max_eta: int | None = None,
    open_only: bool | None = True,
) -> list[RestaurantSearchOut]:
    query = db.query(Restaurant)

    effective_city = city or user.city
    query = query.filter(Restaurant.city == effective_city)

    if cuisine:
        query = query.filter(Restaurant.cuisine.ilike(cuisine))
    if min_rating is not None:
        query = query.filter(Restaurant.rating >= min_rating)
    if max_price_band is not None:
        query = query.filter(Restaurant.price_band <= max_price_band)
    if open_only:
        query = query.filter(Restaurant.is_open.is_(True))

    restaurants = query.order_by(Restaurant.rating.desc(), Restaurant.id).all()
    results: list[RestaurantSearchOut] = []

    for restaurant in restaurants:
        dishes = db.query(Dish).filter(Dish.restaurant_id == restaurant.id).all()

        if veg_only:
            # Explicit veg filter requires pure veg (or Jain for Jain profiles).
            diet = "jain" if user.diet == "jain" else "veg"
            if not any(d.matches_diet(diet) for d in dishes):
                continue

        if not dishes:
            continue

        # ETA estimate: travel + fastest prep among allowed dishes (or all dishes).
        candidate_dishes = dishes
        if user.diet:
            matching = [d for d in dishes if d.matches_diet(user.diet)]
            if matching:
                candidate_dishes = matching

        min_prep = min(d.prep_minutes for d in candidate_dishes)
        eta = delivery_eta_minutes(
            restaurant.lat,
            restaurant.lng,
            user.lat,
            user.lng,
            min_prep,
        )
        if max_eta is not None and eta > max_eta:
            continue

        payload = RestaurantSearchOut.model_validate(restaurant)
        payload.eta_minutes = eta
        results.append(payload)

    return results
