"""API tests: auth, diet, allergens, carts, closed restaurants, confirmation."""

from __future__ import annotations

from tests.conftest import auth_headers, create_token


# Dataset fixtures (real Twiggy IDs from Stage 1 import)
OPEN_RESTAURANT = "R001"
CLOSED_RESTAURANT = "R013"
VEG_DISH = "D0001"  # Mysore Masala Dosa @ R001, Rs 343, veg
NONVEG_DISH = "D0002"  # Chettinad Chicken @ R001
PEANUT_DISH = "D0010"  # Lemon Rice with peanut allergen @ R001
JAIN_DISH = "D0003"  # Rava Upma, jain_friendly
CLOSED_DISH = "D0301"  # first dish of R013 (25 dishes each; R013 => D0301-D0325)


class TestAuthentication:
    def test_token_creates_fresh_user(self, client):
        data = create_token(client, diet="veg", allergens=["peanuts"], city="Bengaluru")
        assert data["token_type"] == "bearer"
        assert data["access_token"]
        assert data["user_id"]
        # peanut/peanuts normalized
        assert data["profile"]["allergens"] == ["peanut"]
        assert data["profile"]["diet"] == "veg"
        assert data["profile"]["city"] == "Bengaluru"

    def test_protected_route_requires_bearer(self, client):
        resp = client.get("/api/cart")
        assert resp.status_code == 401

    def test_invalid_token_rejected(self, client):
        resp = client.get("/api/cart", headers=auth_headers("not-a-real-token"))
        assert resp.status_code == 401

    def test_valid_token_allows_access(self, client):
        token = create_token(client)["access_token"]
        resp = client.get("/api/cart", headers=auth_headers(token))
        assert resp.status_code == 200
        assert resp.json()["items"] == []


class TestRestaurants:
    def test_get_restaurant_and_menu(self, client):
        token = create_token(client)["access_token"]
        h = auth_headers(token)

        r = client.get(f"/api/restaurants/{OPEN_RESTAURANT}", headers=h)
        assert r.status_code == 200
        body = r.json()
        assert body["id"] == OPEN_RESTAURANT
        assert body["is_open"] is True

        menu = client.get(f"/api/restaurants/{OPEN_RESTAURANT}/menu", headers=h)
        assert menu.status_code == 200
        dishes = menu.json()
        assert len(dishes) == 25
        assert dishes[0]["id"] == "D0001"

    def test_search_by_city_cuisine_rating(self, client):
        token = create_token(client, city="Bengaluru")["access_token"]
        resp = client.get(
            "/api/restaurants",
            headers=auth_headers(token),
            params={
                "city": "Bengaluru",
                "cuisine": "South Indian",
                "min_rating": 3.0,
                "max_price_band": 4,
                "veg": True,
            },
        )
        assert resp.status_code == 200
        rows = resp.json()
        assert len(rows) >= 1
        assert all(r["city"] == "Bengaluru" for r in rows)
        assert all(r["is_open"] for r in rows)
        assert all(r["eta_minutes"] is not None for r in rows)

    def test_closed_restaurant_visible_but_flagged(self, client):
        token = create_token(client)["access_token"]
        resp = client.get(
            f"/api/restaurants/{CLOSED_RESTAURANT}",
            headers=auth_headers(token),
        )
        assert resp.status_code == 200
        assert resp.json()["is_open"] is False


class TestDietRestrictions:
    def test_veg_user_cannot_add_nonveg(self, client):
        token = create_token(client, diet="veg")["access_token"]
        resp = client.post(
            "/api/cart/items",
            headers=auth_headers(token),
            json={"dish_id": NONVEG_DISH, "quantity": 1},
        )
        assert resp.status_code == 400
        assert resp.json()["detail"]["error"] == "diet_restriction"

    def test_jain_user_can_add_jain_dish(self, client):
        token = create_token(client, diet="jain")["access_token"]
        resp = client.post(
            "/api/cart/items",
            headers=auth_headers(token),
            json={"dish_id": JAIN_DISH, "quantity": 1},
        )
        assert resp.status_code == 200
        assert resp.json()["item_count"] == 1

    def test_eggetarian_rejects_nonveg(self, client):
        token = create_token(client, diet="eggetarian")["access_token"]
        resp = client.post(
            "/api/cart/items",
            headers=auth_headers(token),
            json={"dish_id": NONVEG_DISH, "quantity": 1},
        )
        assert resp.status_code == 400
        assert resp.json()["detail"]["error"] == "diet_restriction"


class TestAllergenRestrictions:
    def test_peanut_allergy_blocks_peanut_dish(self, client):
        token = create_token(client, diet="veg", allergens=["peanuts"])["access_token"]
        resp = client.post(
            "/api/cart/items",
            headers=auth_headers(token),
            json={"dish_id": PEANUT_DISH, "quantity": 1},
        )
        assert resp.status_code == 400
        detail = resp.json()["detail"]
        assert detail["error"] == "allergen_restriction"
        assert "peanut" in detail["allergens"]

    def test_safe_dish_allowed_with_allergy(self, client):
        token = create_token(client, diet="veg", allergens=["peanut"])["access_token"]
        resp = client.post(
            "/api/cart/items",
            headers=auth_headers(token),
            json={"dish_id": VEG_DISH, "quantity": 1},
        )
        assert resp.status_code == 200


class TestCart:
    def test_add_update_remove_view(self, client):
        token = create_token(client, diet="veg")["access_token"]
        h = auth_headers(token)

        add = client.post(
            "/api/cart/items",
            headers=h,
            json={"dish_id": VEG_DISH, "quantity": 2},
        )
        assert add.status_code == 200
        body = add.json()
        assert body["item_count"] == 2
        assert body["subtotal"] == 343 * 2

        upd = client.patch(
            f"/api/cart/items/{VEG_DISH}",
            headers=h,
            json={"quantity": 3},
        )
        assert upd.status_code == 200
        assert upd.json()["item_count"] == 3
        assert upd.json()["subtotal"] == 343 * 3

        view = client.get("/api/cart", headers=h)
        assert view.status_code == 200
        assert len(view.json()["items"]) == 1

        rem = client.delete(f"/api/cart/items/{VEG_DISH}", headers=h)
        assert rem.status_code == 200
        assert rem.json()["items"] == []
        assert rem.json()["subtotal"] == 0


class TestClosedRestaurants:
    def test_cannot_add_dish_from_closed_restaurant(self, client):
        # Confirm closed dish id exists under R013
        token = create_token(client, diet="nonveg")["access_token"]
        h = auth_headers(token)
        menu = client.get(f"/api/restaurants/{CLOSED_RESTAURANT}/menu", headers=h)
        assert menu.status_code == 200
        dish_id = menu.json()[0]["id"]

        resp = client.post(
            "/api/cart/items",
            headers=h,
            json={"dish_id": dish_id, "quantity": 1},
        )
        assert resp.status_code == 400
        assert resp.json()["detail"]["error"] == "restaurant_closed"


class TestOrderConfirmation:
    def test_place_requires_confirmation_id(self, client):
        token = create_token(client, diet="veg")["access_token"]
        h = auth_headers(token)
        client.post("/api/cart/items", headers=h, json={"dish_id": VEG_DISH, "quantity": 1})

        bad = client.post(
            "/api/orders",
            headers=h,
            json={"confirmation_id": "00000000-0000-0000-0000-000000000000"},
        )
        assert bad.status_code == 400
        assert bad.json()["detail"]["error"] == "invalid_confirmation"

    def test_preview_and_place_happy_path(self, client):
        token = create_token(client, diet="veg")["access_token"]
        h = auth_headers(token)
        client.post("/api/cart/items", headers=h, json={"dish_id": VEG_DISH, "quantity": 1})

        preview = client.post("/api/orders/preview", headers=h)
        assert preview.status_code == 200
        pdata = preview.json()
        assert pdata["confirmation_id"]
        assert pdata["total"] == 343
        assert pdata["requires_high_value_confirm"] is False
        assert pdata["delivery_eta_minutes"] > 0

        placed = client.post(
            "/api/orders",
            headers=h,
            json={"confirmation_id": pdata["confirmation_id"]},
        )
        assert placed.status_code == 200
        order = placed.json()
        assert order["status"] == "PLACED"
        assert order["total"] == 343

        # Cart cleared after place
        cart = client.get("/api/cart", headers=h)
        assert cart.json()["items"] == []

        tracked = client.get(f"/api/orders/{order['id']}", headers=h)
        assert tracked.status_code == 200
        assert tracked.json()["id"] == order["id"]

    def test_high_value_requires_fresh_confirmation_flag(self, client):
        token = create_token(client, diet="veg")["access_token"]
        h = auth_headers(token)
        # 343 * 6 = 2058 > 2000
        client.post("/api/cart/items", headers=h, json={"dish_id": VEG_DISH, "quantity": 6})

        preview = client.post("/api/orders/preview", headers=h)
        assert preview.status_code == 200
        pdata = preview.json()
        assert pdata["total"] == 2058
        assert pdata["requires_high_value_confirm"] is True

        denied = client.post(
            "/api/orders",
            headers=h,
            json={"confirmation_id": pdata["confirmation_id"], "high_value_confirmed": False},
        )
        assert denied.status_code == 400
        assert denied.json()["detail"]["error"] == "high_value_confirmation_required"

        ok = client.post(
            "/api/orders",
            headers=h,
            json={"confirmation_id": pdata["confirmation_id"], "high_value_confirmed": True},
        )
        assert ok.status_code == 200
        assert ok.json()["total"] == 2058

    def test_stale_confirmation_when_cart_changes(self, client):
        token = create_token(client, diet="veg")["access_token"]
        h = auth_headers(token)
        client.post("/api/cart/items", headers=h, json={"dish_id": VEG_DISH, "quantity": 1})
        preview = client.post("/api/orders/preview", headers=h)
        conf = preview.json()["confirmation_id"]

        client.patch(f"/api/cart/items/{VEG_DISH}", headers=h, json={"quantity": 2})
        resp = client.post("/api/orders", headers=h, json={"confirmation_id": conf})
        assert resp.status_code == 400
        assert resp.json()["detail"]["error"] == "stale_confirmation"


class TestOrderLifecycleAndOwnership:
    def test_simulate_lifecycle_and_cancel(self, client):
        token = create_token(client, diet="veg")["access_token"]
        h = auth_headers(token)
        client.post("/api/cart/items", headers=h, json={"dish_id": VEG_DISH, "quantity": 1})
        conf = client.post("/api/orders/preview", headers=h).json()["confirmation_id"]
        order_id = client.post(
            "/api/orders", headers=h, json={"confirmation_id": conf}
        ).json()["id"]

        flow = ["ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
        for expected in flow:
            sim = client.post(f"/api/orders/{order_id}/simulate", headers=h)
            assert sim.status_code == 200
            assert sim.json()["status"] == expected

        # Cannot cancel after out-for-delivery/delivered — place a new cancellable order
        client.post("/api/cart/items", headers=h, json={"dish_id": VEG_DISH, "quantity": 1})
        conf2 = client.post("/api/orders/preview", headers=h).json()["confirmation_id"]
        order2 = client.post(
            "/api/orders", headers=h, json={"confirmation_id": conf2}
        ).json()["id"]
        cancel = client.post(f"/api/orders/{order2}/cancel", headers=h)
        assert cancel.status_code == 200
        assert cancel.json()["status"] == "CANCELLED"

    def test_user_cannot_access_another_users_order(self, client):
        t1 = create_token(client, diet="veg")["access_token"]
        t2 = create_token(client, diet="veg")["access_token"]
        h1, h2 = auth_headers(t1), auth_headers(t2)

        client.post("/api/cart/items", headers=h1, json={"dish_id": VEG_DISH, "quantity": 1})
        conf = client.post("/api/orders/preview", headers=h1).json()["confirmation_id"]
        order_id = client.post(
            "/api/orders", headers=h1, json={"confirmation_id": conf}
        ).json()["id"]

        forbidden = client.get(f"/api/orders/{order_id}", headers=h2)
        assert forbidden.status_code == 403
