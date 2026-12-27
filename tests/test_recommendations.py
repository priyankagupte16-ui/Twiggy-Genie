import pytest
from streamlit.testing.v1 import AppTest

import frontend.recommendations as recommendations


def test_ranked_dishes_respect_remaining_budget():
    dishes = [{"id": "a", "price": 200, "rating": 5},
              {"id": "b", "price": 100, "rating": 4},
              {"id": "c", "price": 80, "rating": 4.5}]
    assert [d["id"] for d in recommendations.select_dishes(dishes, 120)] == ["c", "b"]
    assert recommendations.select_dishes(dishes, 0) == []


@pytest.mark.asyncio
async def test_menu_fetch_uses_profile_filter():
    from contextlib import asynccontextmanager

    class Client:
        def __init__(self):
            self.calls = []

        @asynccontextmanager
        async def session(self):
            yield self

        async def call_tool(self, name, args):
            self.calls.append((name, args))
            return {"ok": True, "dishes": [{"id": "D0001"}]}, 0

    client = Client()
    menus = await recommendations.fetch_menus(client, [{"id": "R001"}])
    assert menus["R001"][0]["id"] == "D0001"
    assert client.calls == [("get_menu", {"restaurant_id": "R001", "respect_profile": True})]


def test_suggestion_add_and_review_never_places_order(monkeypatch):
    async def menus(client, restaurants):
        return {"R001": [{"id": "D0001", "name": "Dosa", "price": 100, "rating": 4.5,
                          "prep_minutes": 15, "allergens": []}]}

    async def preview(client):
        return {"ok": True, "confirmation_id": "preview", "total": 100}

    monkeypatch.setattr(recommendations, "fetch_menus", menus)
    monkeypatch.setattr(recommendations, "request_order_preview", preview)
    app = AppTest.from_string("""
import streamlit as st
from frontend.recommendations import render_suggestions
class Client:
    async def call_tool(self, name, args):
        assert name == "add_to_cart"
        return {"ok": True, "items": [{"dish_id": "D0001"}], "item_count": 1, "subtotal": 100}, 0
if "mcp_client" not in st.session_state:
    st.session_state["mcp_client"] = Client()
render_suggestions([{"id": "R001", "name": "Kitchen", "is_open": True}], "1")
""").run()
    assert not app.exception
    next(b for b in app.button if b.label == "Add to cart").click().run()
    assert not app.exception
    assert app.session_state["pending_preview"] is None
    next(b for b in app.button if b.label == "Review cart for approval").click().run()
    assert not app.exception
    assert app.session_state["pending_preview"]["confirmation_id"] == "preview"
