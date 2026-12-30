"""Flash Sale Monitoring & Real-Time Event Simulation page."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from database.db import session_scope
from services.alert_service import AlertService
from services.event_processor import event_processor
from services.pricing_service import PricingService
from utils.validators import ValidationError


def render(user: dict) -> None:
    st.markdown("## Flash Sale & Demand Spike Monitoring")
    st.caption(
        "Detects abnormal surges in product views, order velocity, and competitor flash sales "
        "against 30-day baselines, issuing temporary expiring recommendations."
    )

    is_editor = user.get("role") in {"admin", "analyst"}

    c1, c2, c3 = st.columns([1.8, 1.2, 1.2])
    sim_pid = c1.text_input("Product ID for Live Spike / Event Test", value="PRD-000001").strip()
    if c2.button("Scan Marketplace for Spikes", type="primary", use_container_width=True):
        with session_scope() as db:
            scan = AlertService.detect_flash_sales_and_spikes(db)
        st.success(
            f"Scanned {scan['checked_products']} active products; "
            f"detected {len(scan['spikes_detected'])} demand spikes."
        )
        if scan["spikes_detected"]:
            st.dataframe(pd.DataFrame(scan["spikes_detected"]), use_container_width=True, hide_index=True)

    if c3.button("Simulate Flash Demand Spike", disabled=not is_editor, use_container_width=True):
        try:
            with session_scope() as db:
                sim_res = AlertService.simulate_demand_spike(db, sim_pid, actor=user["username"])
            st.warning(
                f"Simulated view + order burst on `{sim_pid}`. "
                f"Alerts created: {sim_res['alerts_created']}."
            )
            if sim_res["spikes_detected"]:
                st.dataframe(
                    pd.DataFrame(sim_res["spikes_detected"]), use_container_width=True, hide_index=True
                )
        except LookupError as exc:
            st.error(str(exc))

    st.divider()
    st.subheader("Real-Time Business Event Simulator")
    with st.form("realtime_event_form"):
        ec1, ec2, ec3, ec4 = st.columns(4)
        ev_type = ec1.selectbox(
            "Event Type",
            [
                "Product Viewed",
                "Product Purchased",
                "Inventory Updated",
                "Competitor Price Changed",
                "Flash Sale Detected",
            ],
        )
        ev_pid = ec2.text_input("Product ID", value="PRD-000002")
        ev_qty = ec3.number_input("Quantity / Stock", min_value=1, value=2, step=1)
        ev_comp_p = ec4.number_input("Competitor Price ($)", min_value=0.5, value=35.0, step=1.0)
        if st.form_submit_button("Dispatch Real-Time Event", disabled=not is_editor):
            payload = {
                "event_type": ev_type,
                "product_id": ev_pid.strip(),
                "quantity": int(ev_qty),
                "stock_quantity": int(ev_qty),
                "competitor_price": float(ev_comp_p),
                "competitor_name": "Amazonia",
            }
            try:
                with session_scope() as db:
                    ev_res = event_processor.process_event(db, payload)
                st.success(f"Event processed: {ev_res}")
            except (ValidationError, LookupError) as exc:
                st.error(str(exc))

    st.divider()
    tab_alerts, tab_flash_recs = st.tabs(["Active Operational Alerts", "Temporary Flash Sale Pricing"])
    with tab_alerts:
        f_sev = st.selectbox("Filter Severity", ["All", "critical", "high", "medium", "low"])
        with session_scope() as db:
            alerts_data = AlertService.list_alerts(db, page=1, page_size=50, severity=f_sev)
        if alerts_data["items"]:
            st.dataframe(pd.DataFrame(alerts_data["items"]), use_container_width=True, hide_index=True)
        else:
            st.info("No alerts found for selected severity.")

    with tab_flash_recs:
        with session_scope() as db:
            recs = PricingService.list_recommendations(db, limit=50)
        flash_only = [r for r in recs if r.get("is_flash_sale")]
        if flash_only:
            st.dataframe(pd.DataFrame(flash_only), use_container_width=True, hide_index=True)
        else:
            st.info("No temporary flash-sale pricing recommendations active.")
