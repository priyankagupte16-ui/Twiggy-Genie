"""Exercise the Discover tab with a local MCP stub."""
from streamlit.testing.v1 import AppTest


def test_discover_menu_and_add_to_cart():
    app = AppTest.from_string("""
import streamlit as st
from agent.schemas import UserProfile
import frontend.discovery as discovery

class Agent:
    class Confirmation:
        def clear(self):
            pass
    confirmation = Confirmation()

def call(name, args):
    if name == "search_restaurants":
        return {"restaurants": [{"id": "R001", "name": "Test Kitchen", "cuisine": "South Indian", "rating": 4.5, "eta_minutes": 25}]}
    if name == "get_menu":
        assert args["respect_profile"] is True
        return {"dishes": [{"id": "D0001", "name": "Dosa", "price": 100, "veg_type": "veg", "spice_level": 2, "prep_minutes": 10, "allergens": []}]}
    if name == "add_to_cart":
        return {"items": [{"dish_id": args["dish_id"], "quantity": args["quantity"]}], "item_count": 1, "subtotal": 100}
discovery._call = call
async def menus(client, restaurants):
    return {r["id"]: call("get_menu", {"respect_profile": True})["dishes"] for r in restaurants}
discovery.fetch_menus = menus
if "profile" not in st.session_state:
    st.session_state["profile"] = UserProfile()
    st.session_state["auth_token"] = "test"
    st.session_state["mcp_client"] = object()
    st.session_state["agent"] = Agent()
    st.session_state["pending_preview"] = {"confirmation_id": "old"}
discovery.render_discovery()
""")
    app.run()
    assert not app.exception
    app.button[0].click().run()
    assert not app.exception
    next(b for b in app.button if b.label == "Add to cart").click().run()
    assert app.session_state["cart"]["subtotal"] == 100
    next(b for b in app.button if b.label == "View safe menu").click().run()
    assert not app.exception
    next(b for b in app.button if b.label == "Add to cart").click().run()
    assert not app.exception
    assert app.session_state["cart"]["subtotal"] == 100
    assert app.session_state["pending_preview"] is None


def test_cancellation_requires_confirmation(monkeypatch):
    import frontend.app as frontend

    calls = []

    async def cancel(client, order_id):
        calls.append(order_id)
        return {"ok": True, "id": order_id, "status": "CANCELLED"}

    monkeypatch.setattr(frontend, "cancel_order_by_id", cancel)
    app = AppTest.from_string("""
import streamlit as st
from frontend.app import _render_orders_panel
if "mcp_client" not in st.session_state:
    st.session_state["mcp_client"] = object()
    st.session_state["orders"] = {}
    st.session_state["active_order_id"] = "order-1"
_render_orders_panel()
""").run()
    next(b for b in app.button if b.label == "Cancel Order").click().run()
    assert not calls
    assert next(b for b in app.button if b.label == "Confirm cancellation").disabled
    app.checkbox[0].check().run()
    next(b for b in app.button if b.label == "Confirm cancellation").click().run()
    assert calls == ["order-1"]
    assert not app.exception
