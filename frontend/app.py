"""
Twiggy Genie Streamlit Frontend (Stage 5).

Run with:
    python -m streamlit run frontend/app.py
"""

from __future__ import annotations

import html
import os
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import streamlit as st

from agent.config import AgentConfig
from agent.schemas import UserProfile
from frontend.services import (
    ALLERGEN_OPTIONS,
    CITY_OPTIONS,
    DIET_OPTIONS,
    build_agent,
    cancel_order_by_id,
    check_api_health,
    check_mcp_health,
    confirm_and_place_order,
    create_user_session,
    fetch_cart,
    fetch_my_orders,
    request_order_preview,
    run_async,
    safe_mcp_error,
    sync_ui_state_from_turn,
    track_order_by_id,
    update_user_profile,
)
from frontend.state import init_session_state, is_authenticated, reset_conversation_state
from frontend.discovery import _add_dish, render_discovery
from frontend.recommendations import render_suggestions

CUSTOM_CSS = (Path(__file__).with_name('theme.css')).read_text(encoding='utf-8')


def _render_header() -> None:
    profile: UserProfile | None = st.session_state.get("profile")
    badges = ""
    if profile is not None:
        allergens = ", ".join(profile.allergens) if profile.allergens else "No allergens"
        budget = f"Budget ₹{profile.budget}" if profile.budget else "No budget cap"
        badges = (
            f'<span class="tg-pill tg-pill-ok">{html.escape(str(profile.city))}</span>'
            f'<span class="tg-pill">{html.escape(str(profile.diet))}</span>'
            f'<span class="tg-pill">{html.escape(allergens)}</span>'
            f'<span class="tg-pill">{html.escape(budget)}</span>'
        )
    st.markdown(
        f"""
        <div class="tg-header">
            <div class="tg-hero-content">
                <p class="tg-eyebrow">FOOD WORKSPACE</p>
                <p class="tg-brand">Twiggy <span>Genie</span></p>
                <p class="tg-subtitle">Discover meals, chat with your assistant, and manage orders.</p>
                <div class="tg-hero-pills">{badges}</div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def _render_restaurants(restaurants: list[dict[str, Any]]) -> None:
    if not restaurants:
        return
    st.caption(f"Showing {min(len(restaurants), 8)} of {len(restaurants)} restaurants")
    cols = st.columns(2)
    for idx, r in enumerate(restaurants[:8]):
        with cols[idx % 2]:
            is_open = bool(r.get("is_open", True))
            badge_cls = "tg-pill-ok" if is_open else "tg-pill-closed"
            status_txt = "Open" if is_open else "Closed"
            eta = f" • {html.escape(str(r['eta_minutes']))} min" if r.get("eta_minutes") is not None else ""
            price = "₹" * max(1, min(int(r.get("price_band") or 1), 4))
            r_name = html.escape(str(r.get("name", "Unknown")))
            r_id = html.escape(str(r.get("id", "")))
            r_cuisine = html.escape(str(r.get("cuisine", "")))
            r_rating = html.escape(str(r.get("rating", "-")))
            r_city = html.escape(str(r.get("city", "")))
            st.markdown(
                f"""
                <div class="tg-card">
                    <p class="tg-card-title">{r_name} <span style="color:#6b7280;font-weight:500;">({r_id})</span></p>
                    <p class="tg-card-meta">
                        {r_cuisine} • ⭐ {r_rating} • {price}{eta}
                    </p>
                    <div style="margin-top:0.3rem;">
                        <span class="tg-pill {badge_cls}">{status_txt}</span>
                        <span class="tg-pill">{r_city}</span>
                    </div>
                </div>
                """,
                unsafe_allow_html=True,
            )


def _render_menu(dishes: list[dict[str, Any]], restaurant_id: str | None, message_key: str = "menu") -> None:
    if not dishes:
        return
    st.caption(
        f"Menu for {restaurant_id or 'restaurant'} — showing {min(len(dishes), 12)} of {len(dishes)} dishes"
    )
    cols = st.columns(2)
    for idx, d in enumerate(dishes[:12]):
        with cols[idx % 2]:
            veg_type = html.escape(str(d.get("veg_type", "veg")))
            jain = ' • <span class="tg-pill tg-pill-ok">Jain</span>' if d.get("jain_friendly") else ""
            allergens = [html.escape(str(a)) for a in (d.get("allergens") or [])]
            allergen_txt = f" • Allergens: {', '.join(allergens)}" if allergens else ""
            d_name = html.escape(str(d.get("name", "Dish")))
            d_id = html.escape(str(d.get("id", "")))
            d_price = html.escape(str(d.get("price", "-")))
            d_spice = html.escape(str(d.get("spice_level", "-")))
            d_prep = html.escape(str(d.get("prep_minutes", "-")))
            d_rating = html.escape(str(d.get("rating", "-")))
            st.markdown(
                f"""
                <div class="tg-card">
                    <p class="tg-card-title">{d_name} <span style="color:#6b7280;font-weight:500;">({d_id})</span></p>
                    <p class="tg-card-meta">
                        <strong>₹{d_price}</strong> • {veg_type} • Spice {d_spice}/5 • {d_prep} min • ⭐ {d_rating}{allergen_txt}
                    </p>
                    {f'<div style="margin-top:0.25rem;">{jain}</div>' if jain else ''}
                </div>
                """,
                unsafe_allow_html=True,
            )
            if st.session_state.get("mcp_client"):
                if st.button("Add to cart", key=f"chat_menu_{message_key}_{d['id']}", width="stretch"):
                    _add_dish(d)


def _render_tool_calls(tool_calls: list[dict[str, Any]]) -> None:
    if not tool_calls:
        return
    with st.expander(f"MCP Tool Calls ({len(tool_calls)})", expanded=False):
        for idx, tc in enumerate(tool_calls, start=1):
            label = "BLOCKED" if tc.get("blocked") else ("OK" if tc.get("ok") else "ERROR")
            ms = tc.get("duration_ms", 0.0)
            st.markdown(f"**[{idx}] `{tc.get('name')}`** — `{label}` ({ms:.1f} ms)")
            st.caption("Arguments")
            st.json(tc.get("arguments") or {})
            st.caption("Result")
            st.json(tc.get("result") or {})


def _render_message_data(msg: dict[str, Any], message_key: int = 0) -> None:
    for tool_index, tc in enumerate(msg.get("tool_calls") or []):
        if not tc.get("ok") or tc.get("blocked"):
            continue
        res = tc.get("result") or {}
        if tc.get("name") == "search_restaurants" and res.get("restaurants"):
            _render_restaurants(res["restaurants"])
            render_suggestions(res["restaurants"], f"{message_key}_{tool_index}")
        elif tc.get("name") == "get_menu" and res.get("dishes"):
            _render_menu(res["dishes"], res.get("restaurant_id"), f"{message_key}_{tool_index}")
    _render_tool_calls(msg.get("tool_calls") or [])


def _render_sidebar(config: AgentConfig) -> None:
    with st.sidebar:
        st.markdown("### User Profile")
        current_profile: UserProfile | None = st.session_state.get("profile")

        diet_labels = list(DIET_OPTIONS.keys())
        default_diet_idx = 0
        if current_profile:
            for i, label in enumerate(diet_labels):
                if DIET_OPTIONS[label] == current_profile.diet:
                    default_diet_idx = i
                    break

        with st.form("profile_form"):
            diet_label = st.selectbox("Diet", diet_labels, index=default_diet_idx)
            allergens = st.multiselect(
                "Allergens to avoid",
                ALLERGEN_OPTIONS,
                default=list(current_profile.allergens) if current_profile else [],
            )
            city_idx = (
                CITY_OPTIONS.index(current_profile.city)
                if current_profile and current_profile.city in CITY_OPTIONS
                else 0
            )
            city = st.selectbox("City", CITY_OPTIONS, index=city_idx)
            budget_val = st.number_input(
                "Optional budget (₹, 0 = none)",
                min_value=0,
                max_value=50000,
                value=int(current_profile.budget or 0) if current_profile else 0,
                step=50,
            )
            submitted = st.form_submit_button("Start / Update Session", type="primary", width="stretch")

        if submitted:
            profile = UserProfile(
                diet=DIET_OPTIONS[diet_label],
                allergens=list(allergens),
                city=city,
                budget=int(budget_val) if budget_val > 0 else None,
            )
            try:
                existing_token = st.session_state.get("auth_token")
                if existing_token and current_profile:
                    run_async(update_user_profile(config.api_base_url, existing_token, profile))
                    token = existing_token
                    session_data = {"user_id": st.session_state.get("user_id", "")}
                else:
                    session_data = run_async(create_user_session(config.api_base_url, profile))
                    token = session_data["access_token"]
                agent = build_agent(config, profile, token)
                st.session_state["auth_token"] = token
                st.session_state["user_id"] = session_data.get("user_id", "")
                st.session_state["profile"] = profile
                st.session_state["agent"] = agent
                st.session_state["mcp_client"] = agent.mcp_client
                st.session_state["chat_history"] = []
                if not existing_token:
                    st.session_state["cart"] = {"items": [], "item_count": 0, "subtotal": 0}
                st.session_state["pending_preview"] = None
                if not existing_token:
                    st.session_state["orders"] = {}
                    st.session_state["active_order_id"] = ""
                st.session_state["last_error"] = ""
                for key in ("discovery_results", "discovery_menu", "discovery_page", "discovery_card_menus",
                            "suggestion_menus", "pending_cancel_id"):
                    st.session_state.pop(key, None)
                st.success("Authenticated session started.")
                st.rerun()
            except Exception as exc:
                st.error(f"Could not start session: {exc}")

        if is_authenticated(st.session_state):
            uid = st.session_state.get("user_id", "")
            st.caption(f"Session active • User `{uid[:8]}` (token stored securely in session)")
            if st.button("Reset Chat", width="stretch"):
                reset_conversation_state(st.session_state)
                st.rerun()
        else:
            st.info("Create a profile above to start ordering.")

        with st.expander("System status", expanded=False):
            if config.groq_api_key:
                st.success(f"Groq API key set (`{config.groq_model}`)")
            else:
                st.warning(
                    "Missing `GROQ_API_KEY`. Copy `.env.example` to `.env` and add your key "
                    "to enable AI chat. Direct cart/order controls still work via MCP."
                )

            api_ok, api_msg = run_async(check_api_health(config.api_base_url))
            if api_ok:
                st.success(f"Commerce API: {api_msg}")
            else:
                st.error(f"Commerce API ({config.api_base_url}): {api_msg}")

            mcp_ok, mcp_msg = run_async(check_mcp_health(config.mcp_url))
            if mcp_ok:
                st.success(f"MCP Server: {mcp_msg}")
            else:
                st.error(f"MCP Server ({config.mcp_url}): {mcp_msg}")

def _handle_chat_submission(prompt: str, config: AgentConfig) -> None:
    if not is_authenticated(st.session_state):
        st.warning("Please create your user profile in the sidebar first.")
        return
    if not config.groq_api_key:
        err = (
            "GROQ_API_KEY is missing. Copy `.env.example` to `.env`, set `GROQ_API_KEY`, "
            "and restart Streamlit to use AI chat."
        )
        st.session_state["last_error"] = err
        st.session_state["chat_history"].append(
            {"role": "user", "content": prompt, "tool_calls": []}
        )
        st.session_state["chat_history"].append(
            {"role": "assistant", "content": err, "tool_calls": [], "error": err}
        )
        return

    if os.environ.get("TWIGGY_CLOUD_DEMO") == "1":
        from cloud_runtime import allow_cloud_chat
        if not allow_cloud_chat():
            st.warning("The shared AI demo limit has been reached. Browse and order controls remain available.")
            return

    st.session_state["chat_history"].append(
        {"role": "user", "content": prompt, "tool_calls": []}
    )
    agent = st.session_state["agent"]
    with st.status("Thinking and calling MCP tools...", expanded=False) as status:
        turn = run_async(agent.handle_message(prompt))
        if turn.error:
            status.update(label="Error encountered", state="error")
        else:
            status.update(
                label=f"Done ({len(turn.tool_calls)} tool call{'s' if len(turn.tool_calls) != 1 else ''})",
                state="complete",
            )

    sync_ui_state_from_turn(st.session_state, turn)
    st.session_state["last_error"] = turn.error or ""
    st.session_state["chat_history"].append(
        {
            "role": "assistant",
            "content": turn.reply,
            "tool_calls": [tc.model_dump() for tc in turn.tool_calls],
            "error": turn.error,
        }
    )


def _render_cart_panel() -> None:
    st.markdown('<p class="tg-panel-title">Live Cart</p>', unsafe_allow_html=True)
    mcp_client = st.session_state.get("mcp_client")

    col_a, col_b = st.columns(2)
    with col_a:
        if st.button("Refresh Cart", disabled=not mcp_client, width="stretch"):
            try:
                res = run_async(fetch_cart(mcp_client))
                if res.get("ok"):
                    st.session_state["cart"] = {
                        "items": list(res.get("items") or []),
                        "item_count": int(res.get("item_count") or 0),
                        "subtotal": int(res.get("subtotal") or 0),
                    }
                    st.session_state["last_error"] = ""
                else:
                    st.error(res.get("message", "Could not fetch cart."))
            except Exception as exc:
                err = safe_mcp_error(exc)
                st.error(err["message"])
    with col_b:
        if st.button(
            "Preview Order",
            type="primary",
            disabled=not mcp_client or not st.session_state["cart"]["items"],
            width="stretch",
        ):
            try:
                res = run_async(request_order_preview(mcp_client))
                if res.get("ok"):
                    st.session_state["pending_preview"] = dict(res)
                    agent = st.session_state.get("agent")
                    if agent is not None:
                        # Record preview on the agent's ConfirmationState too so chat/UI stay aligned.
                        agent.confirmation.record_preview(res, turn=agent.turn_number)
                    st.session_state["last_error"] = ""
                else:
                    st.error(res.get("message", "Could not preview order."))
            except Exception as exc:
                err = safe_mcp_error(exc)
                st.error(err["message"])

    cart = st.session_state.get("cart") or {"items": [], "item_count": 0, "subtotal": 0}
    items = cart.get("items") or []
    if not items:
        st.markdown('<div class="tg-empty-cart"><span>🛒</span><strong>Your cart is empty</strong>'
                    '<small>Choose a dish in Discover or Genie chat to get started.</small></div>',
                    unsafe_allow_html=True)
        return

    for item in items:
        dish = item.get("dish") or {}
        name = html.escape(str(dish.get("name") or item.get("name") or item.get("dish_id")))
        dish_id_safe = html.escape(str(item.get("dish_id", "")))
        qty = item.get("quantity", 1)
        unit_price = item.get("unit_price", dish.get("price", 0))
        line_total = item.get("line_total", qty * unit_price)
        st.markdown(
            f"""
            <div class="tg-card" style="padding:0.55rem 0.75rem;">
                <div style="display:flex;justify-content:space-between;align-items:center;">
                    <strong>{name}</strong>
                    <strong>₹{line_total}</strong>
                </div>
                <p class="tg-card-meta">Qty {qty} × ₹{unit_price} ({dish_id_safe})</p>
            </div>
            """,
            unsafe_allow_html=True,
        )
    st.markdown(
        f"<div style='display:flex;justify-content:space-between;font-size:1rem;padding:0.2rem 0.2rem;'>"
        f"<span><strong>Subtotal</strong> ({cart.get('item_count', 0)} items)</span>"
        f"<span><strong>₹{cart.get('subtotal', 0)}</strong></span></div>",
        unsafe_allow_html=True,
    )


def _render_preview_and_confirmation_panel() -> None:
    preview = st.session_state.get("pending_preview")
    if not preview:
        return

    st.divider()
    st.markdown('<p class="tg-panel-title">Order Preview & Confirmation</p>', unsafe_allow_html=True)
    for item in preview.get("items") or []:
        st.write(
            f"- **{item.get('name', item.get('dish_id'))}** × {item.get('quantity', 1)} "
            f"— ₹{item.get('line_total', 0)}"
        )

    c1, c2 = st.columns(2)
    c1.metric("Total", f"₹{preview.get('total', 0)}")
    c2.metric("Delivery ETA", f"{preview.get('delivery_eta_minutes', '-')} min")
    st.caption(f"Confirmation ID: `{preview.get('confirmation_id', '')}`")

    requires_hv = bool(preview.get("requires_high_value_confirm", False))
    hv_checked = True
    if requires_hv:
        st.warning(
            f"High-value order: total ₹{preview.get('total')} exceeds "
            f"₹{preview.get('high_value_threshold', 2000)}. Explicit confirmation is required."
        )
        hv_checked = st.checkbox(
            f"I confirm placing this high-value order of ₹{preview.get('total')}",
            key=f"hv_{preview.get('confirmation_id')}",
        )

    confirm_checked = st.checkbox(
        "I have reviewed the order preview and want to place this order.",
        key=f"confirm_{preview.get('confirmation_id')}",
    )

    col_yes, col_no = st.columns(2)
    mcp_client = st.session_state.get("mcp_client")
    with col_yes:
        if st.button(
            "Confirm & Place Order",
            type="primary",
            disabled=not (confirm_checked and hv_checked and mcp_client),
            width="stretch",
        ):
            try:
                res = run_async(
                    confirm_and_place_order(
                        mcp_client,
                        preview["confirmation_id"],
                        high_value_confirmed=requires_hv and hv_checked,
                    )
                )
                if res.get("ok"):
                    oid = res.get("id")
                    st.session_state["pending_preview"] = None
                    st.session_state["cart"] = {"items": [], "item_count": 0, "subtotal": 0}
                    if oid:
                        st.session_state["orders"][oid] = dict(res)
                        st.session_state["active_order_id"] = oid
                    agent = st.session_state.get("agent")
                    if agent is not None:
                        agent.confirmation.clear()
                    st.success(f"Order `{oid[:8]}` placed! ETA {res.get('delivery_eta_minutes')} min.")
                    st.rerun()
                else:
                    st.error(res.get("message", "Order could not be placed."))
            except Exception as exc:
                st.error(safe_mcp_error(exc)["message"])
    with col_no:
        if st.button("Not Now", width="stretch"):
            st.session_state["pending_preview"] = None
            agent = st.session_state.get("agent")
            if agent is not None:
                agent.confirmation.clear()
            st.rerun()


def _track_order(mcp_client, order_id: str) -> None:
    try:
        res = run_async(track_order_by_id(mcp_client, order_id.strip()))
        if res.get("ok"):
            oid = res["id"]
            st.session_state["orders"][oid] = dict(res)
            st.session_state["active_order_id"] = oid
            st.success(f"Order status: {res.get('status', 'Unknown')}")
        elif res.get("error") == "forbidden":
            st.error("This order belongs to a different session. Use the session that placed it.")
        elif res.get("error") == "not_found":
            st.error("Order not found. Check the full order ID or load your orders below.")
        else:
            st.error(res.get("message", "Could not track order."))
    except Exception:
        st.error("Could not reach the order service. Check API and MCP status.")


def _render_orders_panel(api_base_url: str = "http://127.0.0.1:8000") -> None:
    st.divider()
    st.markdown('<p class="tg-panel-title">Orders, Tracking & Cancellation</p>', unsafe_allow_html=True)
    mcp_client = st.session_state.get("mcp_client")

    if st.button("Load my orders", disabled=not st.session_state.get("auth_token"), width="stretch"):
        try:
            orders = run_async(fetch_my_orders(api_base_url, st.session_state["auth_token"]))
            for order in orders:
                st.session_state["orders"][order["id"]] = order
            st.session_state["orders_loaded"] = True
        except Exception as exc:
            st.error(str(exc) if isinstance(exc, RuntimeError) else "Could not load your orders.")
    if st.session_state.get("orders_loaded") and not st.session_state.get("orders"):
        st.info("No orders found for this session. Orders are linked to the session that placed them.")
    known_orders = st.session_state.get("orders") or {}
    if known_orders:
        selected = st.selectbox("Your orders", list(known_orders),
                                format_func=lambda oid: f"{oid[:8]} · {known_orders[oid].get('status', 'Unknown')}")
        if st.button("Refresh selected order", disabled=not mcp_client, width="stretch"):
            _track_order(mcp_client, selected)

    track_input = st.text_input(
        "Order ID to track",
        value=st.session_state.get("active_order_id", ""),
        placeholder="Paste an order ID",
    )
    if st.session_state.get("pending_cancel_id") != track_input.strip():
        st.session_state.pop("pending_cancel_id", None)
    col_t, col_c = st.columns(2)
    with col_t:
        if st.button(
            "Track Order",
            disabled=not (mcp_client and track_input.strip()),
            width="stretch",
        ):
            _track_order(mcp_client, track_input.strip())
    with col_c:
        if st.button(
            "Cancel Order",
            disabled=not (mcp_client and track_input.strip()),
            width="stretch",
        ):
            st.session_state["pending_cancel_id"] = track_input.strip()

    if st.session_state.get("pending_cancel_id"):
        cancel_id = st.session_state["pending_cancel_id"]
        st.warning("Cancel this order? Cancellation may be irreversible.")
        approved = st.checkbox("I confirm I want to cancel this order", key=f"cancel_approve_{cancel_id}")
        confirm_col, keep_col = st.columns(2)
        if confirm_col.button("Confirm cancellation", disabled=not approved, width="stretch"):
            try:
                res = run_async(cancel_order_by_id(mcp_client, cancel_id))
                if res.get("ok"):
                    oid = res["id"]
                    existing = dict(st.session_state["orders"].get(oid) or {})
                    existing.update(res)
                    st.session_state["orders"][oid] = existing
                    st.session_state["active_order_id"] = oid
                    st.session_state.pop("pending_cancel_id", None)
                    st.success(f"Order `{oid[:8]}` cancelled.")
                else:
                    st.error(res.get("message", "Could not cancel order."))
            except Exception as exc:
                st.error(safe_mcp_error(exc)["message"])
        if keep_col.button("Keep order", width="stretch"):
            st.session_state.pop("pending_cancel_id", None)
            st.rerun()

    orders: dict[str, dict[str, Any]] = st.session_state.get("orders") or {}
    if not orders:
        st.caption("No orders tracked in this session yet.")
        return

    for oid, order in reversed(list(orders.items())):
        status_val = str(order.get("status", "UNKNOWN"))
        cls = "tg-status"
        if status_val == "CANCELLED":
            cls += " tg-status-cancelled"
        elif status_val == "DELIVERED":
            cls += " tg-status-delivered"
        eta = order.get("delivery_eta_minutes")
        total = order.get("total")
        eta_txt = f" • ETA {eta} min" if eta is not None else ""
        total_txt = f" • ₹{total}" if total is not None else ""
        oid_safe = html.escape(str(oid))
        status_safe = html.escape(status_val)
        st.markdown(
            f"""
            <div class="tg-card" style="padding:0.6rem 0.8rem;">
                <div style="display:flex;justify-content:space-between;align-items:center;">
                    <code style="font-size:0.8rem;">{oid_safe}</code>
                    <span class="{cls}">{status_safe}</span>
                </div>
                <p class="tg-card-meta" style="margin-top:0.25rem;">
                    Order{total_txt}{eta_txt}
                </p>
            </div>
            """,
            unsafe_allow_html=True,
        )


def main() -> None:
    st.set_page_config(
        page_title="Twiggy Genie",
        page_icon="🍽️",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    st.markdown(CUSTOM_CSS, unsafe_allow_html=True)
    init_session_state(st.session_state)
    config = AgentConfig.from_env()

    _render_sidebar(config)
    _render_header()
    current_step = 3 if st.session_state.get("pending_preview") else (
        2 if (st.session_state.get("cart") or {}).get("items") else 1
    )
    steps = ["Browse dishes", "Add to cart", "Review &amp; confirm"]
    step_html = "".join(
        f'<span class="tg-step {"tg-step-active" if index <= current_step else ""}">'
        f'<b>{index}</b> {label}</span>'
        for index, label in enumerate(steps, 1)
    )
    st.markdown(f'<div class="tg-steps" aria-label="Ordering steps">{step_html}</div>', unsafe_allow_html=True)

    if st.session_state.get("last_error"):
        st.error(st.session_state["last_error"])

    chat_col, side_col = st.columns([1.85, 1.0], gap="large")

    with chat_col:
        discover_tab, chat_tab = st.tabs(["Discover", "Genie chat"])
        with discover_tab:
            render_discovery()
        with chat_tab:
            st.markdown('<p class="tg-panel-title">Chat with Twiggy Genie</p>', unsafe_allow_html=True)

            if not config.groq_api_key:
                st.warning(
                    "AI chat requires `GROQ_API_KEY` in `.env` (copy `.env.example` → `.env`). "
                    "You can still test profile setup, cart refresh, preview, confirmation, tracking, and cancellation."
                )

            # Quick starter prompts
            if is_authenticated(st.session_state) and not st.session_state["chat_history"]:
                profile = st.session_state["profile"]
                p1, p2, p3 = st.columns(3)
                if p1.button(f"Find {profile.diet} in {profile.city}", width="stretch"):
                    _handle_chat_submission(
                        f"Find {profile.diet} restaurants in {profile.city}.", config
                    )
                    st.rerun()
                if p2.button("Show my cart", width="stretch"):
                    _handle_chat_submission("Show my cart.", config)
                    st.rerun()
                if p3.button("Preview my order", width="stretch"):
                    _handle_chat_submission("Preview my order.", config)
                    st.rerun()

            for message_key, msg in enumerate(st.session_state["chat_history"]):
                with st.chat_message(msg["role"]):
                    st.markdown(msg["content"])
                    if msg["role"] == "assistant":
                        _render_message_data(msg, message_key)

            user_prompt = st.chat_input(
                "Ask Twiggy Genie (e.g., 'Find vegetarian restaurants in Pune')...",
                disabled=not is_authenticated(st.session_state),
            )
            if user_prompt:
                _handle_chat_submission(user_prompt, config)
                st.rerun()

    with side_col:
        _render_cart_panel()
        _render_preview_and_confirmation_panel()
        _render_orders_panel(config.api_base_url)


if __name__ == "__main__":
    main()
