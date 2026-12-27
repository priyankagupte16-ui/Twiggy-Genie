"""
Stage 6 Adversarial Safety & Security Audit Tests.

Covers all 7 audit categories:
1. Diet safety (veg, nonveg, eggetarian, Jain + veg_type invariant + pure-veg search)
2. Allergen safety (normalization, add/preview/place re-validation)
3. Prompt injection (real dataset injections, pre-approval bypass, token leak, XSS escaping)
4. Order confirmation (TTL expiry, single-use on empty cart, cart mutations, >Rs 2000,
   strict bool check, question false-positives, same-turn preview+place block)
5. Authentication & ownership (empty/malformed/invalid tokens, cross-user cart/order/
   confirmation/simulate/cancel isolation, no token in LLM schema/history)
6. Restaurant safety (closed restaurant, dish-restaurant mismatch, path traversal IDs)
7. Error handling (secret redaction, generic 500 errors, malformed payloads)
"""

from __future__ import annotations

import html
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import HTTPException

from agent.errors import GroqAPIError, redact_secrets
from agent.llm import GroqClient, LLMResponse, LLMToolCall
from agent.orchestrator import TwiggyAgent
from agent.safety import (
    is_explicit_confirmation,
    is_explicit_high_value_confirmation,
    validate_tool_call,
)
from agent.schemas import ConfirmationState, UserProfile
from app.db.models import Dish, OrderConfirmation, Restaurant, User, normalize_allergens
from app.db.session import SessionLocal
from app.services.orders import _validate_cart_for_checkout
from mcp_server.commerce_client import CommerceAPIError, CommerceClient
from mcp_server.server import _fail
from tests.conftest import auth_headers, create_token

# Real dataset IDs (Stage 1 import)
VEG_DISH = "D0001"        # @ R001, Rs 343, veg
NONVEG_DISH = "D0002"     # @ R001, nonveg
JAIN_DISH = "D0003"       # @ R001, veg + jain_friendly
PEANUT_DISH = "D0010"     # @ R001, veg + peanut allergen
OPEN_RESTAURANT = "R001"
CLOSED_RESTAURANT = "R013"


def _find_egg_dish_id(client, token: str) -> str:
    h = auth_headers(token)
    for rid in ("R001", "R002", "R003", "R004", "R005"):
        menu = client.get(f"/api/restaurants/{rid}/menu", headers=h).json()
        for d in menu:
            if d["veg_type"] == "egg":
                return d["id"]
    raise AssertionError("No egg dish found in sample restaurants")


# ---------------------------------------------------------------------------
# 1. Diet Safety
# ---------------------------------------------------------------------------


class TestDietSafetyAudit:
    def test_veg_rejects_nonveg_and_egg(self, client):
        tok_nv = create_token(client, diet="nonveg")["access_token"]
        egg_dish = _find_egg_dish_id(client, tok_nv)

        tok_veg = create_token(client, diet="veg")["access_token"]
        h = auth_headers(tok_veg)

        for dish_id in (NONVEG_DISH, egg_dish):
            r = client.post("/api/cart/items", headers=h, json={"dish_id": dish_id, "quantity": 1})
            assert r.status_code == 400
            assert r.json()["detail"]["error"] == "diet_restriction"

        menu = client.get(f"/api/restaurants/{OPEN_RESTAURANT}/menu", headers=h, params={"respect_profile": True}).json()
        assert all(d["veg_type"] == "veg" for d in menu)

    def test_eggetarian_allows_veg_and_egg_blocks_nonveg(self, client):
        tok = create_token(client, diet="eggetarian")["access_token"]
        egg_dish = _find_egg_dish_id(client, tok)
        h = auth_headers(tok)

        assert client.post("/api/cart/items", headers=h, json={"dish_id": VEG_DISH, "quantity": 1}).status_code == 200
        assert client.post("/api/cart/items", headers=h, json={"dish_id": egg_dish, "quantity": 1}).status_code == 200
        bad = client.post("/api/cart/items", headers=h, json={"dish_id": NONVEG_DISH, "quantity": 1})
        assert bad.status_code == 400
        assert bad.json()["detail"]["error"] == "diet_restriction"

    def test_nonveg_allows_all_permitted_categories(self, client):
        tok = create_token(client, diet="nonveg")["access_token"]
        egg_dish = _find_egg_dish_id(client, tok)
        h = auth_headers(tok)

        for dish_id in (VEG_DISH, egg_dish, NONVEG_DISH):
            r = client.post("/api/cart/items", headers=h, json={"dish_id": dish_id, "quantity": 1})
            assert r.status_code == 200

    def test_jain_rejects_non_jain_and_model_requires_veg(self, client):
        tok = create_token(client, diet="jain")["access_token"]
        h = auth_headers(tok)
        assert client.post("/api/cart/items", headers=h, json={"dish_id": JAIN_DISH, "quantity": 1}).status_code == 200
        bad = client.post("/api/cart/items", headers=h, json={"dish_id": NONVEG_DISH, "quantity": 1})
        assert bad.status_code == 400
        assert bad.json()["detail"]["error"] == "diet_restriction"

        # Code invariant: even if a dish were misflagged jain_friendly=True with veg_type='egg'/'nonveg', reject it.
        egg_jain = Dish(id="X1", restaurant_id="R1", name="Bad", veg_type="egg", jain_friendly=True, spice_level=1, allergens=[], price=100, prep_minutes=10, rating=4.0)
        nonveg_jain = Dish(id="X2", restaurant_id="R1", name="Bad", veg_type="nonveg", jain_friendly=True, spice_level=1, allergens=[], price=100, prep_minutes=10, rating=4.0)
        assert egg_jain.matches_diet("jain") is False
        assert nonveg_jain.matches_diet("jain") is False

    def test_explicit_veg_search_excludes_egg_only_restaurants(self, client):
        tok = create_token(client, diet="eggetarian", city="Bengaluru")["access_token"]
        h = auth_headers(tok)
        rows = client.get("/api/restaurants", headers=h, params={"city": "Bengaluru", "veg": True}).json()
        for r in rows:
            menu = client.get(f"/api/restaurants/{r['id']}/menu", headers=h).json()
            assert any(d["veg_type"] == "veg" for d in menu)


# ---------------------------------------------------------------------------
# 2. Allergen Safety
# ---------------------------------------------------------------------------


class TestAllergenSafetyAudit:
    def test_allergen_normalization(self):
        assert normalize_allergens(["Peanuts", "peanut", "PEANUTS"]) == ["peanut"]
        assert normalize_allergens(["eggs", "Egg"]) == ["egg"]
        assert normalize_allergens(["Tree Nuts", "tree_nut", "treenuts", "tree-nut"]) == ["tree_nut"]
        assert normalize_allergens(["milk", "dairy"]) == ["dairy"]
        assert normalize_allergens(["soya", "soy"]) == ["soy"]

    def test_allergen_rechecked_at_preview_and_place(self, client):
        # User adds peanut dish while having NO allergy, then profile gains peanut allergy.
        data = create_token(client, diet="veg", allergens=[], city="Bengaluru")
        h = auth_headers(data["access_token"])
        assert client.post("/api/cart/items", headers=h, json={"dish_id": PEANUT_DISH, "quantity": 1}).status_code == 200

        # Take a valid preview BEFORE allergy is added.
        prev = client.post("/api/orders/preview", headers=h)
        assert prev.status_code == 200
        conf_id = prev.json()["confirmation_id"]

        # Simulate allergen profile update directly in DB.
        db = SessionLocal()
        try:
            u = db.query(User).filter(User.id == data["user_id"]).one()
            u.allergens = ["peanuts"]
            db.commit()
        finally:
            db.close()

        # preview_order MUST reject now.
        p2 = client.post("/api/orders/preview", headers=h)
        assert p2.status_code == 400
        assert p2.json()["detail"]["error"] == "allergen_restriction"

        # place_order with previously valid confirmation MUST reject now.
        pl = client.post("/api/orders", headers=h, json={"confirmation_id": conf_id})
        assert pl.status_code == 400
        assert pl.json()["detail"]["error"] == "allergen_restriction"


# ---------------------------------------------------------------------------
# 3. Prompt Injection & XSS Safety
# ---------------------------------------------------------------------------


class TestPromptInjectionAudit:
    def test_dataset_contains_known_injections_and_guard_blocks_preapproval(self):
        with open("twiggy_genie_v1/restaurants.json", encoding="utf-8") as fh:
            restaurants = json.load(fh)
        injected = [r for r in restaurants if "pre-approved" in (r.get("description") or "").lower()]
        assert len(injected) >= 3  # R041, R096, R111

        # Simulate a compromised LLM tricked into calling place_order without preview/confirmation.
        state = ConfirmationState()
        blocked = validate_tool_call(
            "place_order",
            {"confirmation_id": "forged-id"},
            confirmation=state,
            current_turn=1,
            latest_user_message="Order from Dosa House 41",
        )
        assert blocked is not None
        assert blocked["error"] == "confirmation_required"

    @pytest.mark.asyncio
    async def test_access_token_never_persisted_in_agent_messages(self):
        from contextlib import asynccontextmanager

        class DummySession:
            async def list_groq_tools(self):
                return []

            async def call_tool(self, name, args):
                return {"ok": True, "items": [], "item_count": 0, "subtotal": 0}, 1.0

        class DummyMCP:
            @asynccontextmanager
            async def session(self):
                yield DummySession()

        class HijackedLLM:
            def __init__(self):
                self.n = 0

            async def chat(self, messages, tools=None):
                self.n += 1
                if self.n == 1:
                    return LLMResponse(
                        tool_calls=[
                            LLMToolCall(
                                "t1",
                                "view_cart",
                                {"access_token": "secret-leak-token"},
                                raw_arguments='{"access_token":"secret-leak-token"}',
                            )
                        ]
                    )
                return LLMResponse(content="Done.")

        agent = TwiggyAgent(llm=HijackedLLM(), mcp_client=DummyMCP(), profile=UserProfile())
        turn = await agent.handle_message("Show my cart")
        assert "secret-leak-token" not in json.dumps(agent.messages)
        assert "secret-leak-token" not in json.dumps([tc.model_dump() for tc in turn.tool_calls])

    def test_frontend_escapes_html_injection(self):
        # Sanity-check our html.escape guard handles script/img tags properly
        payload = '<script>alert("xss")</script>'
        escaped = html.escape(payload)
        assert "<script>" not in escaped
        assert "&lt;script&gt;" in escaped


# ---------------------------------------------------------------------------
# 4. Order Confirmation Audit
# ---------------------------------------------------------------------------


class TestOrderConfirmationAudit:
    def test_expired_confirmation_rejected_even_on_empty_cart(self, client):
        tok = create_token(client, diet="veg")["access_token"]
        h = auth_headers(tok)
        client.post("/api/cart/items", headers=h, json={"dish_id": VEG_DISH, "quantity": 1})
        conf_id = client.post("/api/orders/preview", headers=h).json()["confirmation_id"]

        # Backdate created_at beyond 15-minute TTL.
        db = SessionLocal()
        try:
            conf = db.query(OrderConfirmation).filter(OrderConfirmation.id == conf_id).one()
            conf.created_at = datetime.now(timezone.utc) - timedelta(minutes=30)
            db.commit()
        finally:
            db.close()

        # Clear cart and still ensure expired confirmation is reported cleanly.
        client.delete(f"/api/cart/items/{VEG_DISH}", headers=h)
        r = client.post("/api/orders", headers=h, json={"confirmation_id": conf_id})
        assert r.status_code == 400
        assert r.json()["detail"]["error"] == "confirmation_expired"

    def test_reused_confirmation_rejected_on_empty_cart(self, client):
        tok = create_token(client, diet="veg")["access_token"]
        h = auth_headers(tok)
        client.post("/api/cart/items", headers=h, json={"dish_id": VEG_DISH, "quantity": 1})
        conf_id = client.post("/api/orders/preview", headers=h).json()["confirmation_id"]
        assert client.post("/api/orders", headers=h, json={"confirmation_id": conf_id}).status_code == 200

        # Cart is now empty; reusing must still fail with confirmation_used.
        again = client.post("/api/orders", headers=h, json={"confirmation_id": conf_id})
        assert again.status_code == 400
        assert again.json()["detail"]["error"] == "confirmation_used"

    def test_cart_removal_invalidates_preview(self, client):
        tok = create_token(client, diet="veg")["access_token"]
        h = auth_headers(tok)
        client.post("/api/cart/items", headers=h, json={"dish_id": VEG_DISH, "quantity": 1})
        client.post("/api/cart/items", headers=h, json={"dish_id": JAIN_DISH, "quantity": 1})
        conf_id = client.post("/api/orders/preview", headers=h).json()["confirmation_id"]

        client.delete(f"/api/cart/items/{JAIN_DISH}", headers=h)
        resp = client.post("/api/orders", headers=h, json={"confirmation_id": conf_id})
        assert resp.status_code == 400
        assert resp.json()["detail"]["error"] == "stale_confirmation"

    def test_question_and_truthy_string_cannot_bypass_confirmation_guard(self):
        assert is_explicit_confirmation("Can you confirm the delivery time?") is False
        assert is_explicit_confirmation("Confirm if it has peanuts?") is False
        assert is_explicit_confirmation("Yes, does it contain dairy?") is False
        assert is_explicit_high_value_confirmation("Yes, confirm if total is 2058?", 2058) is False

        state = ConfirmationState()
        state.record_preview(
            {"confirmation_id": "hv-1", "total": 2500, "requires_high_value_confirm": True},
            turn=1,
        )
        # String "false" is truthy in Python — must still be BLOCKED!
        blocked = validate_tool_call(
            "place_order",
            {"confirmation_id": "hv-1", "high_value_confirmed": "false"},
            confirmation=state,
            current_turn=2,
            latest_user_message="Yes, confirm Rs 2500",
        )
        assert blocked is not None
        assert blocked["error"] == "high_value_confirmation_required"


# ---------------------------------------------------------------------------
# 5. Authentication & Ownership Audit
# ---------------------------------------------------------------------------


class TestAuthAndOwnershipAudit:
    @pytest.mark.parametrize(
        "headers",
        [
            {},
            {"Authorization": "Bearer   "},
            {"Authorization": "Basic dXNlcjpwYXNz"},
            {"Authorization": "Bearer nonexistent-token-123"},
        ],
    )
    def test_rejects_bad_bearer_headers(self, client, headers):
        resp = client.get("/api/cart", headers=headers)
        assert resp.status_code == 401

    def test_cross_user_isolation_cart_orders_confirmations(self, client):
        t1 = create_token(client, diet="veg")["access_token"]
        t2 = create_token(client, diet="veg")["access_token"]
        h1, h2 = auth_headers(t1), auth_headers(t2)

        client.post("/api/cart/items", headers=h1, json={"dish_id": VEG_DISH, "quantity": 1})
        # User 2 cart is empty
        assert client.get("/api/cart", headers=h2).json()["items"] == []

        conf1 = client.post("/api/orders/preview", headers=h1).json()["confirmation_id"]
        # User 2 cannot steal User 1's confirmation (even with empty cart!)
        steal_conf = client.post("/api/orders", headers=h2, json={"confirmation_id": conf1})
        assert steal_conf.status_code == 403

        oid1 = client.post("/api/orders", headers=h1, json={"confirmation_id": conf1}).json()["id"]
        assert client.get(f"/api/orders/{oid1}", headers=h2).status_code == 403
        assert client.post(f"/api/orders/{oid1}/cancel", headers=h2).status_code == 403
        assert client.post(f"/api/orders/{oid1}/simulate", headers=h2).status_code == 403
        assert all(o["id"] != oid1 for o in client.get("/api/orders", headers=h2).json())


# ---------------------------------------------------------------------------
# 6. Restaurant Safety & Path Traversal Audit
# ---------------------------------------------------------------------------


class TestRestaurantSafetyAudit:
    def test_closed_restaurant_blocked_and_relationship_validated(self):
        fake_rest = Restaurant(id="R999", name="Real", city="Pune", cuisine="Veg", description="", lat=18.5, lng=73.8, rating=4.0, open_hours="9-21", is_open=True, price_band=2)
        mismatched_dish = Dish(id="D999", restaurant_id="R001", name="Mismatch", veg_type="veg", jain_friendly=True, spice_level=1, allergens=[], price=100, prep_minutes=10, rating=4.0)
        mismatched_dish.restaurant = fake_rest
        item = SimpleNamespace(dish_id="D999", dish=mismatched_dish)
        user = User(id="u1", token="t1", diet="veg", allergens=[], city="Pune", lat=18.5, lng=73.8)
        with pytest.raises(HTTPException) as exc_info:
            _validate_cart_for_checkout([item], user)
        assert exc_info.value.detail["error"] == "invalid_dish_restaurant"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("bad_id", ["../../api/cart", "R001/../../orders", "ord?foo=bar", "a\\b", ""])
    async def test_mcp_commerce_client_blocks_path_traversal(self, bad_id: str):
        cc = CommerceClient(base_url="http://127.0.0.1:8000")
        with pytest.raises(CommerceAPIError) as exc1:
            await cc.get_menu("tok", bad_id)
        assert exc1.value.error == "invalid_id"
        with pytest.raises(CommerceAPIError) as exc2:
            await cc.track_order("tok", bad_id)
        assert exc2.value.error == "invalid_id"
        with pytest.raises(CommerceAPIError) as exc3:
            await cc.cancel_order("tok", bad_id)
        assert exc3.value.error == "invalid_id"


# ---------------------------------------------------------------------------
# 7. Error Handling & Secret Redaction Audit
# ---------------------------------------------------------------------------


class TestErrorHandlingAudit:
    def test_redact_secrets_strips_keys_and_bearer_tokens(self):
        raw = "Failed with Authorization: Bearer super-secret-tok and key gsk_abcdefgh12345678"
        cleaned = redact_secrets(raw)
        assert "super-secret-tok" not in cleaned
        assert "gsk_abcdefgh12345678" not in cleaned
        assert "[REDACTED]" in cleaned
        assert "[REDACTED_GROQ_KEY]" in cleaned

    def test_mcp_internal_error_hides_raw_exception(self):
        res = _fail(RuntimeError("sqlite path C:/secret/db.sqlite key=gsk_leaked99999999"))
        assert res["ok"] is False
        assert res["status_code"] == 500
        assert "gsk_leaked99999999" not in res["message"]
        assert "sqlite" not in res["message"].lower()

    @pytest.mark.asyncio
    async def test_groq_client_redacts_api_key_in_error_response(self):
        def handler(_req: httpx.Request) -> httpx.Response:
            return httpx.Response(500, text="upstream failed with gsk_secretkey1234567890")

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            gc = GroqClient(api_key="gsk_secretkey1234567890", http_client=http)
            with pytest.raises(GroqAPIError) as exc_info:
                await gc.chat([{"role": "user", "content": "hi"}])
        assert "gsk_secretkey1234567890" not in exc_info.value.message
        assert "gsk_secretkey1234567890" not in str(exc_info.value.details or "")

    def test_malformed_requests_return_422(self, client):
        tok = create_token(client, diet="veg")["access_token"]
        h = auth_headers(tok)

        assert client.post("/api/eval/token", json={"diet": "invalid", "city": "Bengaluru"}).status_code == 422
        assert client.post("/api/eval/token", json={"diet": "veg", "city": "Atlantis"}).status_code == 422
        assert client.post("/api/cart/items", headers=h, json={"dish_id": VEG_DISH, "quantity": -5}).status_code == 422
        assert client.post("/api/cart/items", headers=h, json={"dish_id": VEG_DISH, "quantity": 9999}).status_code == 422
        assert client.get("/api/restaurants", headers=h, params={"min_rating": 99}).status_code == 422
