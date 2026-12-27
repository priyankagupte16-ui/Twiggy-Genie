"""Eval token endpoint — creates a fresh user profile and bearer token."""

from __future__ import annotations

import secrets
import uuid

from fastapi import APIRouter

from app.db.models import User
from app.deps import CurrentUser, DbSession
from app.schemas.eval import EvalTokenRequest, EvalTokenResponse
from app.services.geo import coords_for_city

router = APIRouter(prefix="/api/eval", tags=["eval"])


@router.patch("/profile")
def update_eval_profile(payload: EvalTokenRequest, db: DbSession, user: CurrentUser) -> dict:
    """Update the authenticated profile while retaining its orders and identity."""
    if payload.lat is not None and payload.lng is not None:
        user.lat, user.lng = payload.lat, payload.lng
    elif payload.city != user.city:
        user.lat, user.lng = coords_for_city(payload.city)
    user.diet = payload.diet
    user.allergens = payload.allergens
    user.city = payload.city
    user.budget = payload.budget
    db.commit()
    return {"user_id": user.id, "profile": payload.model_dump(exclude={"lat", "lng"})}


@router.post("/token", response_model=EvalTokenResponse)
def create_eval_token(payload: EvalTokenRequest, db: DbSession) -> EvalTokenResponse:
    if payload.lat is not None and payload.lng is not None:
        lat, lng = payload.lat, payload.lng
    else:
        lat, lng = coords_for_city(payload.city)

    token = secrets.token_urlsafe(32)
    user = User(
        id=str(uuid.uuid4()),
        token=token,
        diet=payload.diet,
        allergens=payload.allergens,
        city=payload.city,
        budget=payload.budget,
        lat=lat,
        lng=lng,
    )
    db.add(user)
    db.commit()

    return EvalTokenResponse(
        access_token=token,
        token_type="bearer",
        user_id=user.id,
        profile={
            "diet": user.diet,
            "allergens": user.allergens,
            "city": user.city,
            "budget": user.budget,
            "lat": user.lat,
            "lng": user.lng,
        },
    )
