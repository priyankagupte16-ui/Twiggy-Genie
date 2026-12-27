"""Quick live smoke test against a running Twiggy Commerce API."""

from __future__ import annotations

import httpx

BASE = "http://127.0.0.1:8000"


def main() -> None:
    with httpx.Client(base_url=BASE, timeout=10.0) as h:
        print("health", h.get("/health").json())

        tok = h.post(
            "/api/eval/token",
            json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru"},
        ).json()
        headers = {"Authorization": f"Bearer {tok['access_token']}"}
        print("token ok", tok["user_id"][:8])

        search = h.get(
            "/api/restaurants",
            headers=headers,
            params={"city": "Bengaluru", "veg": True, "min_rating": 4},
        )
        print("search", search.status_code, "count", len(search.json()))

        menu = h.get("/api/restaurants/R001/menu", headers=headers)
        print("menu", menu.status_code, "dishes", len(menu.json()))

        cart = h.post(
            "/api/cart/items",
            headers=headers,
            json={"dish_id": "D0001", "quantity": 1},
        )
        print("cart add", cart.status_code, cart.json()["subtotal"])

        prev = h.post("/api/orders/preview", headers=headers)
        pdata = prev.json()
        print("preview", prev.status_code, pdata["total"], pdata["confirmation_id"][:8])

        order = h.post(
            "/api/orders",
            headers=headers,
            json={"confirmation_id": pdata["confirmation_id"]},
        )
        odata = order.json()
        print("place", order.status_code, odata["status"], odata["id"][:8])

        sim = h.post(f"/api/orders/{odata['id']}/simulate", headers=headers)
        print("simulate", sim.status_code, sim.json()["status"])

        paths = sorted(h.get("/openapi.json").json()["paths"])
        print("endpoints:")
        for p in paths:
            print(" ", p)


if __name__ == "__main__":
    main()
