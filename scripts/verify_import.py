"""
Stage 1 verification: report exact imported record counts and sanity checks
against the real Twiggy dataset JSON files.
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.db.models import Dish, Restaurant, normalize_allergen
from app.db.session import DATABASE_PATH, SessionLocal
from sqlalchemy import func, select

DATASET_DIR = PROJECT_ROOT / "twiggy_genie_v1"


def load_json(name: str):
    path = DATASET_DIR / name
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)


def main() -> int:
    if not DATABASE_PATH.is_file():
        print(f"ERROR: database not found at {DATABASE_PATH}")
        print("Run: python scripts/import_data.py")
        return 1

    source_restaurants = load_json("restaurants.json")
    source_dishes = load_json("dishes.json")
    source_rids = {r["id"] for r in source_restaurants}
    source_dids = {d["id"] for d in source_dishes}

    session = SessionLocal()
    errors: list[str] = []

    try:
        restaurant_count = session.scalar(select(func.count()).select_from(Restaurant))
        dish_count = session.scalar(select(func.count()).select_from(Dish))

        db_rids = set(session.scalars(select(Restaurant.id)).all())
        db_dids = set(session.scalars(select(Dish.id)).all())

        open_count = session.scalar(
            select(func.count()).select_from(Restaurant).where(Restaurant.is_open.is_(True))
        )
        closed_count = session.scalar(
            select(func.count()).select_from(Restaurant).where(Restaurant.is_open.is_(False))
        )

        veg_counts = dict(
            session.execute(
                select(Dish.veg_type, func.count()).group_by(Dish.veg_type)
            ).all()
        )
        jain_count = session.scalar(
            select(func.count()).select_from(Dish).where(Dish.jain_friendly.is_(True))
        )

        # Orphan FK check
        orphan_dishes = session.scalars(
            select(Dish.id).where(~Dish.restaurant_id.in_(select(Restaurant.id)))
        ).all()

        # Sample ID preservation
        sample_r = session.get(Restaurant, "R001")
        sample_d = session.get(Dish, "D0001")

        # Allergen normalization check (peanut/peanuts)
        allergen_counter: Counter[str] = Counter()
        peanut_variants = 0
        for allergens in session.scalars(select(Dish.allergens)).all():
            for a in allergens or []:
                allergen_counter[a] += 1
                if a.lower() in ("peanut", "peanuts"):
                    peanut_variants += 1
                    if a != "peanut":
                        errors.append(f"Unnormalized peanut allergen value: {a!r}")

        # Diet profile probes
        diet_probes = {}
        sample_dishes = session.scalars(select(Dish).limit(50)).all()
        for diet in ("veg", "nonveg", "eggetarian", "jain"):
            diet_probes[diet] = sum(1 for d in sample_dishes if d.matches_diet(diet))

        print("=" * 60)
        print("Twiggy Genie - Stage 1 Import Verification")
        print("=" * 60)
        print(f"Database path:           {DATABASE_PATH}")
        print()
        print("--- Exact imported record counts ---")
        print(f"Restaurants in DB:       {restaurant_count}")
        print(f"Dishes in DB:            {dish_count}")
        print(f"Source restaurants.json: {len(source_restaurants)}")
        print(f"Source dishes.json:      {len(source_dishes)}")
        print()
        print("--- ID preservation ---")
        print(f"Restaurant IDs match:    {db_rids == source_rids}")
        print(f"Dish IDs match:          {db_dids == source_dids}")
        print(f"Sample R001 present:     {sample_r is not None} ({sample_r.name if sample_r else 'missing'})")
        print(f"Sample D0001 present:    {sample_d is not None} ({sample_d.name if sample_d else 'missing'})")
        print(f"D0001 restaurant_id:     {sample_d.restaurant_id if sample_d else 'n/a'}")
        print()
        print("--- Referential integrity ---")
        print(f"Orphan dish refs:        {len(orphan_dishes)}")
        print()
        print("--- Restaurant status ---")
        print(f"Open:                    {open_count}")
        print(f"Closed:                  {closed_count}")
        print()
        print("--- Dish dietary breakdown ---")
        for key in sorted(veg_counts):
            print(f"  veg_type={key!r:10s} {veg_counts[key]}")
        print(f"  jain_friendly=True     {jain_count}")
        print()
        print("--- Allergens (normalized) ---")
        for key, count in sorted(allergen_counter.items()):
            print(f"  {key}: {count}")
        print(f"  peanut token check:    all values == 'peanut' ({peanut_variants} dishes tagged)")
        print(f"  normalize('peanuts'):  {normalize_allergen('peanuts')!r}")
        print()
        print("--- Diet profile support (first 50 dishes matching) ---")
        for diet, n in diet_probes.items():
            print(f"  {diet}: {n}/50")
        print("=" * 60)

        if restaurant_count != 120:
            errors.append(f"Expected 120 restaurants, got {restaurant_count}")
        if dish_count != 3000:
            errors.append(f"Expected 3000 dishes, got {dish_count}")
        if db_rids != source_rids:
            errors.append("Restaurant ID set does not match restaurants.json")
        if db_dids != source_dids:
            errors.append("Dish ID set does not match dishes.json")
        if orphan_dishes:
            errors.append(f"Found orphan dishes: {orphan_dishes[:5]}")
        if sample_r is None or sample_d is None:
            errors.append("Required sample IDs R001 / D0001 missing")
        if sample_d and sample_d.restaurant_id != "R001":
            errors.append("D0001 should reference R001")

        if errors:
            print("FAILED checks:")
            for err in errors:
                print(f"  - {err}")
            return 1

        print("RESULT: PASS - all Stage 1 checks succeeded.")
        return 0
    finally:
        session.close()


if __name__ == "__main__":
    raise SystemExit(main())
