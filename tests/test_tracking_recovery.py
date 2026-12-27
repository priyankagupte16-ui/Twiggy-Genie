from streamlit.testing.v1 import AppTest

from tests.conftest import auth_headers, create_token


def test_profile_update_keeps_order_ownership(client):
    session = create_token(client)
    headers = auth_headers(session["access_token"])
    assert client.post("/api/cart/items", headers=headers,
                       json={"dish_id": "D0001", "quantity": 1}).status_code == 200
    preview = client.post("/api/orders/preview", headers=headers).json()
    order = client.post("/api/orders", headers=headers,
                        json={"confirmation_id": preview["confirmation_id"]}).json()
    update = client.patch("/api/eval/profile", headers=headers,
                          json={"diet": "veg", "allergens": ["dairy"], "city": "Pune"})
    assert update.status_code == 200
    assert update.json()["user_id"] == session["user_id"]
    assert client.get(f"/api/orders/{order['id']}", headers=headers).status_code == 200
    assert client.get("/api/orders", headers=headers).json()[0]["id"] == order["id"]
    other = auth_headers(create_token(client)["access_token"])
    assert client.get(f"/api/orders/{order['id']}", headers=other).status_code == 403
    assert client.patch("/api/eval/profile", json={"diet": "veg", "city": "Pune"}).status_code == 401


def test_load_and_refresh_order_from_ui(monkeypatch):
    import frontend.app as frontend

    async def load(url, token):
        assert token == "test-token"
        return [{"id": "order-123", "status": "PLACED"}]

    async def track(client, order_id):
        assert order_id == "order-123"
        return {"ok": True, "id": order_id, "status": "PREPARING"}

    monkeypatch.setattr(frontend, "fetch_my_orders", load)
    monkeypatch.setattr(frontend, "track_order_by_id", track)
    app = AppTest.from_string("""
import streamlit as st
from frontend.app import _render_orders_panel
if "mcp_client" not in st.session_state:
    st.session_state["mcp_client"] = object()
    st.session_state["auth_token"] = "test-token"
    st.session_state["orders"] = {}
_render_orders_panel()
""").run()
    next(b for b in app.button if b.label == "Load my orders").click().run()
    assert not app.exception
    next(b for b in app.button if b.label == "Refresh selected order").click().run()
    assert not app.exception
    assert app.session_state["orders"]["order-123"]["status"] == "PREPARING"
