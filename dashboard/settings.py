"""Administrator Settings page: guardrails, ML model selection, and approval modes."""

from __future__ import annotations

import streamlit as st

from config import get_runtime_config, save_runtime_config


def render(user: dict) -> None:
    st.markdown("## Platform Settings & Pricing Guardrails")
    is_admin = user.get("role") == "admin"

    if not is_admin:
        st.warning("Read-only view: sign in as `admin` in the sidebar to modify platform settings.")

    cfg = get_runtime_config()

    with st.form("settings_form"):
        c1, c2, c3 = st.columns(3)
        min_margin = c1.number_input(
            "Minimum Profit Margin (%)",
            min_value=0.0,
            max_value=80.0,
            value=float(cfg.get("min_profit_margin", 0.12)) * 100.0,
            step=1.0,
        )
        max_inc = c2.number_input(
            "Max Price Increase (%)",
            min_value=1.0,
            max_value=100.0,
            value=float(cfg.get("max_price_increase_pct", 0.20)) * 100.0,
            step=1.0,
        )
        max_dec = c3.number_input(
            "Max Price Decrease (%)",
            min_value=1.0,
            max_value=90.0,
            value=float(cfg.get("max_price_decrease_pct", 0.20)) * 100.0,
            step=1.0,
        )

        c4, c5, c6 = st.columns(3)
        interval_min = c4.number_input(
            "Pricing Update Interval (Minutes)",
            min_value=5,
            max_value=1440,
            value=int(cfg.get("pricing_update_interval_minutes", 60)),
            step=5,
        )
        fc_model = c5.selectbox(
            "Forecasting Model",
            ["xgboost", "random_forest", "best"],
            index=["xgboost", "random_forest", "best"].index(
                cfg.get("forecasting_model", "xgboost")
                if cfg.get("forecasting_model", "xgboost") in {"xgboost", "random_forest", "best"}
                else "xgboost"
            ),
        )
        objective = c6.selectbox(
            "Optimization Objective",
            ["profit", "revenue"],
            index=0 if cfg.get("optimization_objective", "profit") == "profit" else 1,
        )

        auto_mode = st.checkbox(
            "Enable Automatic Pricing (bypass manual approval queue when guardrails pass)",
            value=bool(cfg.get("auto_approve_pricing", False)),
        )

        st.markdown("#### Flash Sale Detection Thresholds")
        t1, t2, t3 = st.columns(3)
        view_ratio = t1.number_input(
            "View Spike Ratio (vs 30d Baseline)",
            min_value=1.2,
            max_value=10.0,
            value=float(cfg.get("flash_sale_view_spike_ratio", 2.5)),
            step=0.1,
        )
        order_ratio = t2.number_input(
            "Order Spike Ratio (vs 30d Baseline)",
            min_value=1.2,
            max_value=10.0,
            value=float(cfg.get("flash_sale_order_spike_ratio", 2.0)),
            step=0.1,
        )
        comp_drop = t3.number_input(
            "Competitor Drop Alert Threshold (%)",
            min_value=5.0,
            max_value=60.0,
            value=float(cfg.get("competitor_drop_alert_pct", 0.15)) * 100.0,
            step=1.0,
        )

        save_btn = st.form_submit_button("Save Settings", type="primary", disabled=not is_admin)
        if save_btn:
            updated = save_runtime_config(
                {
                    "min_profit_margin": round(min_margin / 100.0, 4),
                    "max_price_increase_pct": round(max_inc / 100.0, 4),
                    "max_price_decrease_pct": round(max_dec / 100.0, 4),
                    "pricing_update_interval_minutes": int(interval_min),
                    "forecasting_model": fc_model,
                    "optimization_objective": objective,
                    "auto_approve_pricing": bool(auto_mode),
                    "flash_sale_view_spike_ratio": float(view_ratio),
                    "flash_sale_order_spike_ratio": float(order_ratio),
                    "competitor_drop_alert_pct": round(comp_drop / 100.0, 4),
                }
            )
            st.success("Configuration saved successfully!")
            st.json(updated)
