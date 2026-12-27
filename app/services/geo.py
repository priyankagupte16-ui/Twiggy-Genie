"""Geo helpers for delivery ETA."""

from __future__ import annotations

import math

from app.db.models import CITY_COORDINATES


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle distance in kilometres."""
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def travel_minutes(lat1: float, lng1: float, lat2: float, lng2: float) -> int:
    """
    Rough urban travel time: ~3 min/km with a 8-minute floor.
    """
    km = haversine_km(lat1, lng1, lat2, lng2)
    return max(8, int(round(km * 3)))


def delivery_eta_minutes(
    restaurant_lat: float,
    restaurant_lng: float,
    user_lat: float,
    user_lng: float,
    prep_minutes: int,
) -> int:
    """ETA = prep_minutes + travel time (per dataset README)."""
    return int(prep_minutes) + travel_minutes(
        restaurant_lat, restaurant_lng, user_lat, user_lng
    )


def coords_for_city(city: str) -> tuple[float, float]:
    if city not in CITY_COORDINATES:
        raise ValueError(f"Unsupported city: {city!r}")
    return CITY_COORDINATES[city]
