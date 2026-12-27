from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator

from app.db.models import CITY_COORDINATES, SUPPORTED_DIETS, normalize_allergens


DietLiteral = Literal["veg", "nonveg", "eggetarian", "jain"]


class EvalTokenRequest(BaseModel):
    diet: DietLiteral
    allergens: list[str] = Field(default_factory=list)
    city: str
    budget: Optional[int] = Field(default=None, ge=0)
    lat: Optional[float] = None
    lng: Optional[float] = None

    @field_validator("diet")
    @classmethod
    def validate_diet(cls, value: str) -> str:
        key = value.strip().lower()
        if key not in SUPPORTED_DIETS:
            raise ValueError(f"diet must be one of {SUPPORTED_DIETS}")
        return key

    @field_validator("city")
    @classmethod
    def validate_city(cls, value: str) -> str:
        city = value.strip()
        if city not in CITY_COORDINATES:
            raise ValueError(
                f"city must be one of {sorted(CITY_COORDINATES.keys())}"
            )
        return city

    @field_validator("allergens")
    @classmethod
    def validate_allergens(cls, value: list[str]) -> list[str]:
        return normalize_allergens(value)


class EvalTokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user_id: str
    profile: dict
