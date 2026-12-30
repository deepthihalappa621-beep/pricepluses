"""AI Dynamic Pricing Engine page: optimization, elasticity explanation, approval workflow."""

from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from config import get_runtime_config
from database.db import session_scope
from services.pricing_service import PricingService
from services.product_service import ProductService
from utils.helpers import format_currency
from utils.validators import ValidationError


def render(user: dict) -> None:
    st.markdown("## AI Dynamic Pricing Engine")
    st.caption(
        "Combines XGBoost/Random Forest demand forecasts, price elasticity, inventory health, "
        "competitor benchmarks, and margin guardrails."
    )

    cfg = get_runtime_config()
    auto_mode = bool(cfg.get("auto_approve_pricing", False))
    st.info(
        f"Current Mode: **{'Automatic Pricing Enabled' if auto_mode else 'Human Approval Required (Default)'}** | "
        f"Min Margin: **{cfg['min_profit_margin']*100:.0f}%** | "
        f"Max Change: **+{cfg['max_price_increase_pct']*100:.0f}% / -{cfg['max_price_decrease_pct']*100:.0f}%**"
    )

    col_sel1, col_sel2, col_sel3 = st.columns([2, 1.2, 1.2])
    product_id = col_sel1.text_input("Product ID", value="PRD-000001").strip()
    objective = col_sel2.selectbox(
        "Optimization Objective",
        ["profit", "revenue"],
        index=0 if cfg.get("optimization_objective", "profit") == "profit" else 1,
    )
    calc_clicked = col_sel3.button("Calculate Optimal Price", type="primary", use_container_width=True)

    with session_scope() as db:
        prod_obj = ProductService.get_product(db, product_id) if product_id else None
        prod = ProductService.to_dict(prod_obj) if prod_obj else None

    if prod is None:
        st.warning(f"Product `{product_id}` not found.")
        return

    st.markdown(f"### {prod['product_name']} (`{prod['product_id']}`)")
    st.caption(
        f"Category: **{prod['category']}** | Cost: **{format_currency(prod['cost_price'])}** | "
        f"Bounds: **[{format_currency(prod['minimum_price'])}, {format_currency(prod['maximum_price'])}]** | "
        f"Stock: **{prod['stock_quantity']}** units"
    )

    if calc_clicked:
        with session_scope() as db:
            res = PricingService.calculate_recommendation(
                db, product_id=product_id, objective=objective, actor=user["username"]
            )
        st.session_state["last_pricing_result"] = res

    res = st.session_state.get("last_pricing_result")
    if res and res.get("product_id") == product_id:
        m1, m2, m3, m4, m5, m6 = st.columns(6)
        delta_pct = (
            (res["recommended_price"] - res["current_price"]) / max(res["current_price"], 0.01) * 100.0
        )
        m1.metric("Current Price", format_currency(res["current_price"]))
        m2.metric("AI Recommended", format_currency(res["recommended_price"]), f"{delta_pct:+.1f}%")
        m3.metric("Competitor Avg", format_currency(res["competitor_avg_price"]))
        m4.metric("Predicted Demand/Day", f"{res['predicted_demand']:.2f}")
        m5.metric("Expected 7d Revenue", format_currency(res["expected_revenue"]))
        m6.metric("Expected 7d Profit", format_currency(res["expected_profit"]))

        # Elasticity explanation box
        el_info = res.get("elasticity_details", {})
        st.markdown(f"**Recommendation Rationale:** {res['reason']}")
        st.markdown(
            f"**Price Elasticity (`{res['price_elasticity']}` | Confidence: `{el_info.get('confidence', 'medium')}`):** "
            f"{el_info.get('interpretation', '')}"
        )
        if el_info.get("warning"):
            st.warning(el_info["warning"])
        st.caption(el_info.get("caveat", ""))

        # Action Buttons
        is_admin = user.get("role") == "admin"
        a1, a2, a3, _ = st.columns([1.2, 1.2, 1.4, 2])
        if a1.button("Approve Price", type="primary", disabled=not is_admin):
            try:
                with session_scope() as db:
                    appr = PricingService.approve_recommendation(
                        db,
                        product_id=product_id,
                        recommendation_id=res["recommendation_id"],
                        actor=user["username"],
                    )
                st.success(
                    f"Approved! Price updated from {format_currency(appr['old_price'])} "
                    f"to {format_currency(appr['new_price'])}."
                )
            except (ValidationError, LookupError) as exc:
                st.error(str(exc))

        if a2.button("Reject Recommendation", disabled=not is_admin):
            try:
                with session_scope() as db:
                    PricingService.reject_recommendation(
                        db,
                        product_id=product_id,
                        recommendation_id=res["recommendation_id"],
                        actor=user["username"],
                    )
                st.info("Recommendation rejected. Product price unchanged.")
            except LookupError as exc:
                st.error(str(exc))

        if a3.button("Reset to Original Price", disabled=not is_admin):
            with session_scope() as db:
                hist = PricingService.get_price_history(db, product_id, limit=1)
                if hist:
                    orig_price = hist[0]["old_price"]
                    try:
                        PricingService.approve_recommendation(
                            db,
                            product_id=product_id,
                            override_price=orig_price,
                            actor=f"{user['username']}:reset",
                        )
                        st.success(f"Price reset to {format_currency(orig_price)}.")
                    except ValidationError as exc:
                        st.error(str(exc))
                else:
                    st.info("No prior price history entry to revert to.")

        if not is_admin:
            st.caption("Sign in as `admin` in the sidebar to approve, reject, or reset prices.")

        # Candidate Price Optimization Curve
        curve = res.get("candidate_curve", [])
        if curve:
            cdf = pd.DataFrame(curve)
            fig = go.Figure()
            fig.add_trace(
                go.Scatter(
                    x=cdf["candidate_price"],
                    y=cdf["expected_revenue"],
                    mode="lines+markers",
                    name="Expected 7d Revenue ($)",
                    line=dict(color="#2563EB", width=2.5),
                )
            )
            fig.add_trace(
                go.Scatter(
                    x=cdf["candidate_price"],
                    y=cdf["expected_profit"],
                    mode="lines+markers",
                    name="Expected 7d Profit ($)",
                    line=dict(color="#10B981", width=2.5),
                )
            )
            fig.add_vline(
                x=res["recommended_price"],
                line_dash="dash",
                line_color="#F59E0B",
                annotation_text=f"Recommended (${res['recommended_price']:.2f})",
            )
            fig.update_layout(
                title="Price Optimization Simulation Curve",
                xaxis_title="Candidate Price ($)",
                yaxis_title="Projected 7-Day Value ($)",
                height=360,
                template="plotly_dark",
                paper_bgcolor="rgba(0,0,0,0)",
                plot_bgcolor="rgba(0,0,0,0)",
            )
            st.plotly_chart(fig, use_container_width=True)

    st.divider()
    tab_hist, tab_recs = st.tabs(["Product Price History", "Recent Recommendations Queue"])
    with tab_hist:
        with session_scope() as db:
            hist_rows = PricingService.get_price_history(db, product_id, limit=30)
        if hist_rows:
            st.dataframe(pd.DataFrame(hist_rows), use_container_width=True, hide_index=True)
        else:
            st.info("No price changes recorded yet for this product.")

    with tab_recs:
        with session_scope() as db:
            recs = PricingService.list_recommendations(db, limit=30)
        if recs:
            st.dataframe(pd.DataFrame(recs), use_container_width=True, hide_index=True)
        else:
            st.info("No recommendations queued yet.")
