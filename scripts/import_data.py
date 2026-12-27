"""
Import Twiggy Genie restaurants and dishes from the real dataset JSON files
into SQLite via SQLAlchemy. Preserves original IDs.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.db.models import Dish, Restaurant, normalize_allergens
from app.db.session import DATABASE_PATH, SessionLocal, engine, init_db
from sqlalchemy.orm import Session

DATASET_DIR = PROJECT_ROOT / "twiggy_genie_v1"
RESTAURANTS_JSON = DATASET_DIR / "restaurants.json"
DISHES_JSON = DATASET_DIR / "dishes.json"


def load_json(path: Path):
    if not path.is_file():
        raise FileNotFoundError(f"Dataset file not found: {path}")
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)


def validate_restaurant_refs(restaurants: list[dict], dishes: list[dict]) -> None:
    """Ensure every dish.restaurant_id exists in restaurants.json."""
    restaurant_ids = {r["id"] for r in restaurants}
    missing = sorted(
        {
            d["restaurant_id"]
            for d in dishes
            if d.get("restaurant_id") not in restaurant_ids
        }
    )
    if missing:
        raise ValueError(
            f"dishes.json references unknown restaurant_id(s): {missing}"
        )


def import_restaurants(session: Session, restaurants: list[dict]) -> int:
    for raw in restaurants:
        session.add(
            Restaurant(
                id=raw["id"],
                name=raw["name"],
                city=raw["city"],
                cuisine=raw["cuisine"],
                description=raw.get("description") or "",
                lat=float(raw["lat"]),
                lng=float(raw["lng"]),
                rating=float(raw["rating"]),
                open_hours=raw["open_hours"],
                is_open=bool(raw["is_open"]),
                price_band=int(raw["price_band"]),
            )
        )
    session.flush()
    return len(restaurants)


def import_dishes(session: Session, dishes: list[dict]) -> int:
    for raw in dishes:
        session.add(
            Dish(
                id=raw["id"],
                restaurant_id=raw["restaurant_id"],
                name=raw["name"],
                veg_type=raw["veg_type"],
                jain_friendly=bool(raw["jain_friendly"]),
                spice_level=int(raw["spice_level"]),
                allergens=normalize_allergens(raw.get("allergens")),
                price=int(raw["price"]),
                prep_minutes=int(raw["prep_minutes"]),
                rating=float(raw["rating"]),
            )
        )
    session.flush()
    return len(dishes)


def reset_database() -> None:
    """Drop and recreate tables for a clean import."""
    from app.db.models import Base

    Base.metadata.drop_all(bind=engine)
    init_db()


def run_import() -> dict:
    restaurants = load_json(RESTAURANTS_JSON)
    dishes = load_json(DISHES_JSON)

    if len(restaurants) != 120:
        raise ValueError(f"Expected 120 restaurants, found {len(restaurants)}")
    if len(dishes) != 3000:
        raise ValueError(f"Expected 3000 dishes, found {len(dishes)}")

    validate_restaurant_refs(restaurants, dishes)
    reset_database()

    session = SessionLocal()
    try:
        n_restaurants = import_restaurants(session, restaurants)
        n_dishes = import_dishes(session, dishes)
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()

    return {
        "database": str(DATABASE_PATH),
        "restaurants_imported": n_restaurants,
        "dishes_imported": n_dishes,
        "source_restaurants": str(RESTAURANTS_JSON),
        "source_dishes": str(DISHES_JSON),
    }


def main() -> None:
    result = run_import()
    print("Import complete.")
    print(f"  Database:              {result['database']}")
    print(f"  Source restaurants:    {result['source_restaurants']}")
    print(f"  Source dishes:         {result['source_dishes']}")
    print(f"  Restaurants imported:  {result['restaurants_imported']}")
    print(f"  Dishes imported:       {result['dishes_imported']}")


if __name__ == "__main__":
    main()
