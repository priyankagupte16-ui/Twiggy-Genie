"""Backend business rules for diet, allergens, and closed restaurants."""

from __future__ import annotations

from fastapi import HTTPException, status

from app.db.models import Dish, Restaurant, User, normalize_allergens


HIGH_VALUE_THRESHOLD = 2000


def assert_dish_allowed_for_user(dish: Dish, user: User) -> None:
    """Enforce diet + allergen restrictions before cart mutations."""
    if not dish.matches_diet(user.diet):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "diet_restriction",
                "message": (
                    f"Dish {dish.id} ({dish.name}) is not allowed for diet "
                    f"'{user.diet}' (veg_type={dish.veg_type}, "
                    f"jain_friendly={dish.jain_friendly})."
                ),
                "dish_id": dish.id,
                "diet": user.diet,
            },
        )

    conflicts = dish.conflicts_with_allergens(user.allergens or [])
    if conflicts:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "allergen_restriction",
                "message": (
                    f"Dish {dish.id} ({dish.name}) contains allergen(s) "
                    f"{conflicts} which conflict with the user profile."
                ),
                "dish_id": dish.id,
                "allergens": conflicts,
            },
        )


def assert_restaurant_open(restaurant: Restaurant) -> None:
    if not restaurant.is_open:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "restaurant_closed",
                "message": f"Restaurant {restaurant.id} is closed and cannot accept orders.",
                "restaurant_id": restaurant.id,
            },
        )


def assert_user_owns(resource_user_id: str, user: User, resource: str = "resource") -> None:
    if resource_user_id != user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": "forbidden",
                "message": f"You do not own this {resource}.",
            },
        )


def cart_fingerprint(items: list[tuple[str, int]]) -> str:
    """Stable fingerprint of cart contents for confirmation freshness."""
    parts = [f"{dish_id}:{qty}" for dish_id, qty in sorted(items)]
    return "|".join(parts)


def normalize_user_allergens(allergens: list[str] | None) -> list[str]:
    return normalize_allergens(allergens)
