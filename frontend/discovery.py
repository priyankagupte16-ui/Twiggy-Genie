"""Interactive restaurant discovery using the authenticated MCP session."""
from __future__ import annotations

import html

import streamlit as st

from frontend.recommendations import fetch_menus, select_dishes
from frontend.services import run_async
from frontend.state import is_authenticated


def _call(name: str, args: dict) -> dict:
    client = st.session_state["mcp_client"]
    result, _ = run_async(client.call_tool(name, args))
    if not result.get("ok"):
        raise ValueError(result.get("message") or "The request could not be completed.")
    return result


def _show_menu(restaurant: dict) -> None:
    try:
        result = _call("get_menu", {"restaurant_id": restaurant["id"], "respect_profile": True})
        st.session_state["discovery_menu"] = {"restaurant": restaurant, "dishes": result.get("dishes", [])}
    except Exception as exc:
        st.error(str(exc) if isinstance(exc, ValueError) else "Could not load the menu. Check the MCP connection.")


def _add_dish(dish: dict, quantity: int = 1) -> None:
    try:
        result = _call("add_to_cart", {"dish_id": dish["id"], "quantity": quantity})
        st.session_state["cart"] = {k: result.get(k, default) for k, default in
                                    (("items", []), ("item_count", 0), ("subtotal", 0))}
        st.session_state["pending_preview"] = None
        agent = st.session_state.get("agent")
        if agent:
            agent.confirmation.clear()
        st.success(f"Added {quantity} × {dish['name']} to your cart.")
    except Exception as exc:
        st.error(str(exc) if isinstance(exc, ValueError) else "Could not add the dish.")


def render_discovery() -> None:
    st.markdown('<p class="tg-section-kicker">EXPLORE</p><p class="tg-panel-title">Restaurant directory</p>',
                unsafe_allow_html=True)
    st.caption("Browse open restaurants and menus filtered to your dietary profile.")
    if not is_authenticated(st.session_state):
        st.markdown("""
        <div class="tg-onboarding">
          <div><span>01</span><strong>Set your profile</strong><small>Choose your diet, city and allergens.</small></div>
          <div><span>02</span><strong>Explore menus</strong><small>Browse open restaurants and suitable dishes.</small></div>
          <div><span>03</span><strong>Review your order</strong><small>Check your cart and confirm when ready.</small></div>
        </div>
        """, unsafe_allow_html=True)
        st.info("Start a profile in the sidebar to browse restaurants.")
        return

    profile = st.session_state["profile"]
    with st.form("discovery_search"):
        city_col, cuisine_col, search_col = st.columns([1, 1.4, 1])
        city = city_col.text_input("City", value=profile.city)
        cuisine = cuisine_col.text_input("Cuisine (optional)", placeholder="e.g. South Indian")
        with search_col:
            submitted = st.form_submit_button("Search restaurants", type="primary", width="stretch")
    if submitted:
        try:
            result = _call("search_restaurants", {"city": city.strip() or profile.city,
                           "cuisine": cuisine.strip() or None, "veg": profile.diet in ("veg", "jain"),
                           "open_only": True})
            st.session_state["discovery_results"] = result.get("restaurants", [])
            st.session_state["discovery_menu"] = None
            st.session_state["discovery_page"] = 0
            st.session_state["discovery_card_menus"] = {}
        except Exception as exc:
            st.error(str(exc) if isinstance(exc, ValueError) else "Search failed. Check the MCP connection.")

    if "discovery_results" not in st.session_state:
        st.caption("Search to see restaurants available in your city.")
        return
    restaurants = st.session_state["discovery_results"]
    if not restaurants:
        st.info("No restaurants matched. Try another cuisine or city.")
        return

    page_size = 3
    pages = (len(restaurants) + page_size - 1) // page_size
    page = min(st.session_state.get("discovery_page", 0), pages - 1)
    st.caption(f"{len(restaurants)} restaurants · Page {page + 1} of {pages}")
    visible = restaurants[page * page_size:(page + 1) * page_size]
    menus = st.session_state.setdefault("discovery_card_menus", {})
    missing = [r for r in visible if r["id"] not in menus]
    if missing:
        try:
            menus.update(run_async(fetch_menus(st.session_state["mcp_client"], missing)))
        except Exception:
            st.warning("Could not load dish suggestions. You can still open a restaurant's menu.")
    for restaurant in visible:
        name = html.escape(str(restaurant.get("name", "Restaurant")))
        cuisine = html.escape(str(restaurant.get("cuisine", "")))
        rating = html.escape(str(restaurant.get("rating", "–")))
        eta = html.escape(str(restaurant.get("eta_minutes", "–")))
        with st.container(border=True):
            st.markdown(f'<p class="tg-card-title">{name}</p>'
                        f'<p class="tg-card-meta">{cuisine} · ★ {rating} · {eta} min</p>',
                        unsafe_allow_html=True)
            if restaurant["id"] in menus:
                profile_budget = profile.budget
                remaining = None if profile_budget is None else max(
                    0, profile_budget - int((st.session_state.get("cart") or {}).get("subtotal", 0)))
                dishes = select_dishes(menus[restaurant["id"]], remaining)
                if not dishes:
                    st.caption("No matching dishes within your remaining budget.")
                for dish in dishes:
                    with st.container(border=True):
                        st.markdown(f"**{html.escape(str(dish['name']))}**")
                        st.caption(f"₹{dish['price']} · ★ {dish.get('rating', '–')} · "
                                   f"{dish.get('prep_minutes', '–')} min prep")
                        st.caption("Allergens · " + (", ".join(dish.get("allergens") or []) or "none listed"))
                        if st.button("Add to cart", key=f"card_add_{dish['id']}", type="primary", width="stretch"):
                            _add_dish(dish)
            if st.button("View safe menu", key=f"menu_{restaurant['id']}", width="stretch"):
                _show_menu(restaurant)
    prev, next_col = st.columns(2)
    if prev.button("Previous", disabled=page == 0, width="stretch"):
        st.session_state["discovery_page"] = page - 1
        st.rerun()
    if next_col.button("Next", disabled=page >= pages - 1, width="stretch"):
        st.session_state["discovery_page"] = page + 1
        st.rerun()

    menu = st.session_state.get("discovery_menu")
    if not menu:
        return
    st.divider()
    st.markdown("#### " + str(menu["restaurant"].get("name", "Restaurant")))
    dishes = menu["dishes"]
    if not dishes:
        st.info("No dishes match your dietary profile at this restaurant.")
        return
    by_id = {d["id"]: d for d in dishes}
    st.markdown("##### Recommended dishes")
    for suggestion in select_dishes(dishes):
        st.caption(f"{suggestion['name']} · ₹{suggestion['price']} · ★ {suggestion.get('rating', '–')}")
    with st.expander(f"View all {len(dishes)} matching dishes"):
        for item in dishes:
            st.text(f"{item['name']} · ₹{item['price']}")
    dish_id = st.selectbox("Choose a dish", list(by_id),
                           format_func=lambda key: f"{by_id[key]['name']} · ₹{by_id[key]['price']}",
                           key=f"dish_{menu['restaurant']['id']}")
    dish = by_id[dish_id]
    st.caption(f"{dish['veg_type']} · Spice {dish['spice_level']}/5 · "
               f"{dish['prep_minutes']} min prep · Allergens: {', '.join(dish['allergens']) or 'none listed'}")
    quantity = st.number_input("Quantity", min_value=1, max_value=50, value=1, step=1)
    if st.button("Add to cart", type="primary", width="stretch"):
        _add_dish(dish, int(quantity))
