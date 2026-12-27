"""Twiggy Commerce API (FastAPI)."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api import cart, eval, orders, restaurants
from app.db.session import init_db


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Ensure commerce tables exist; restaurant/dish rows come from Stage 1 import.
    init_db()
    yield


app = FastAPI(
    title="Twiggy Commerce API",
    version="2.0.0",
    description="Stage 2 commerce API over the Twiggy Genie dataset.",
    lifespan=lifespan,
)

app.include_router(eval.router)
app.include_router(restaurants.router)
app.include_router(cart.router)
app.include_router(orders.router)


@app.get("/health")
def health():
    return {"status": "ok"}
