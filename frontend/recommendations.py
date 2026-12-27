"""Menu suggestions and explicit cart actions for restaurant search results."""
from __future__ import annotations

import streamlit as st

from frontend.services import request_order_preview, run_async


async def fetch_menus(client, restaurants: list[dict]) -> dict:
    """Read profile-filtered menus from the same authenticated MCP session."""
    menus = {}
    async with client.session() as session:
        for restaurant in restaurants:
            result, _ = await session.call_tool(
                "get_menu", {"restaurant_id": restaurant["id"], "respect_profile": True}
            )
            if result.get("ok"):
                menus[restaurant["id"]] = result.get("dishes") or []
    return menus


def select_dishes(dishes: list[dict], budget: int | None = None) -> list[dict]:
    """Rank actual menu items, respecting the remaining budget when supplied."""
    eligible = [d for d in dishes if budget is None or d.get("price", 0) <= budget]
    return sorted(eligible, key=lambda d: (-float(d.get("rating") or 0), d.get("price", 0)))[:3]


def render_suggestions(restaurants: list[dict], message_key: str) -> None:
    client = st.session_state.get("mcp_client")
    if not client:
        return
    open_restaurants = [r for r in restaurants if r.get("is_open", True) and r.get("id")][:3]
    if not open_restaurants:
        return
    cache = st.session_state.setdefault("suggestion_menus", {})
    missing = [r for r in open_restaurants if r["id"] not in cache]
    if missing:
        try:
            with st.spinner("Loading profile-filtered menus…"):
                cache.update(run_async(fetch_menus(client, missing)))
        except Exception:
            st.warning("Could not load suggested dishes. Open the restaurant in Discover or retry.")
        if any(r["id"] not in cache for r in missing):
            st.button("Retry loading dishes", key=f"retry_suggestions_{message_key}")
    profile = st.session_state.get("profile")
    budget = getattr(profile, "budget", None)
    if budget is not None:
        budget = max(0, budget - int((st.session_state.get("cart") or {}).get("subtotal", 0)))
    st.markdown("#### Suggested dishes")
    st.caption("From open restaurants, filtered for your profile. Add a dish to the cart to review it.")
    for restaurant in open_restaurants:
        if restaurant["id"] not in cache:
            continue
        with st.expander(str(restaurant.get("name", restaurant["id"])), expanded=True):
            dishes = select_dishes(cache[restaurant["id"]], budget)
            if not dishes:
                st.caption("No matching dishes within your remaining budget.")
            for dish in dishes:
                with st.container(border=True):
                    st.text(str(dish.get("name", dish["id"])))
                    st.caption(f"₹{dish.get('price', '–')} · ★ {dish.get('rating', '–')} · "
                               f"{dish.get('prep_minutes', '–')} min prep")
                    st.caption("Allergens: " + (", ".join(dish.get("allergens") or []) or "none listed"))
                    if st.button("Add to cart", key=f"suggest_{message_key}_{dish['id']}", width="stretch"):
                        try:
                            result, _ = run_async(client.call_tool("add_to_cart", {"dish_id": dish["id"], "quantity": 1}))
                            if not result.get("ok"):
                                st.error(result.get("message", "Could not add the dish."))
                                continue
                            st.session_state["cart"] = {k: result.get(k, default) for k, default in
                                                        (("items", []), ("item_count", 0), ("subtotal", 0))}
                            st.session_state["pending_preview"] = None
                            agent = st.session_state.get("agent")
                            if agent:
                                agent.confirmation.clear()
                            st.success("Added to cart. Review the order before confirming.")
                        except Exception:
                            st.error("Could not add the dish. Check the MCP connection.")
    if (st.session_state.get("cart") or {}).get("items"):
        if st.button("Review cart for approval", key=f"review_suggestions_{message_key}", width="stretch"):
            try:
                preview = run_async(request_order_preview(client))
                if not preview.get("ok"):
                    st.error(preview.get("message", "Could not preview the order."))
                else:
                    st.session_state["pending_preview"] = preview
                    agent = st.session_state.get("agent")
                    if agent:
                        agent.confirmation.record_preview(preview, turn=agent.turn_number)
                    st.success("Preview ready. Review and confirm in the order panel.")
            except Exception:
                st.error("Could not preview the order.")
