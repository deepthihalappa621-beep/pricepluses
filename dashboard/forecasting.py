"""Demand Forecasting page: historical sales, ML forecasts, and RF vs XGBoost comparison."""

from __future__ import annotations

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from database.db import session_scope
from ml.train import run_training_pipeline
from services.analytics_service import AnalyticsService


def render(user: dict) -> None:
    st.markdown("## Demand Forecasting & Model Performance")
    st.caption(
        "Chronologically validated XGBoost & Random Forest demand forecasts with confidence intervals. "
        "Note: Forecasts include uncertainty bounds and should not be treated as guaranteed sales."
    )

    c1, c2, c3 = st.columns([2, 1, 1.2])
    pid = c1.text_input("Product ID", value="PRD-000001", key="forecast_pid").strip()
    horizon = c2.slider("Forecast Horizon (Days)", min_value=7, max_value=30, value=14)
    retrain_clicked = c3.button(
        "Retrain ML Models",
        disabled=user.get("role") != "admin",
        use_container_width=True,
    )

    if retrain_clicked:
        with st.spinner("Retraining Random Forest & XGBoost on latest sales history..."):
            meta = run_training_pipeline()
        st.success(f"Retraining complete! Best model: **{meta['best_model_name']}**")

    if not pid:
        return

    try:
        with session_scope() as db:
            data = AnalyticsService.get_product_forecast(
                db, product_id=pid, horizon_days=horizon, persist=False
            )
    except LookupError as exc:
        st.error(str(exc))
        return

    if data.get("insufficient_data_warning"):
        st.warning(data["insufficient_data_warning"])

    st.markdown(f"### {data['product_name']} (`{data['product_id']}`) — Model: `{data['model_version']}`")

    hist_df = pd.DataFrame(data["history"])
    fc_df = pd.DataFrame(data["forecast"])

    fig = go.Figure()
    if not hist_df.empty:
        fig.add_trace(
            go.Scatter(
                x=hist_df["date"],
                y=hist_df["actual_demand"],
                mode="lines+markers",
                name="Historical Daily Sales",
                line=dict(color="#1E40AF", width=2),
            )
        )
    if not fc_df.empty:
        fig.add_trace(
            go.Scatter(
                x=fc_df["forecast_date"],
                y=fc_df["predicted_demand"],
                mode="lines+markers",
                name="Predicted Demand",
                line=dict(color="#10B981", width=2.5, dash="dash"),
            )
        )
        fig.add_trace(
            go.Scatter(
                x=list(fc_df["forecast_date"]) + list(fc_df["forecast_date"])[::-1],
                y=list(fc_df["confidence_upper"]) + list(fc_df["confidence_lower"])[::-1],
                fill="toself",
                fillcolor="rgba(16, 185, 129, 0.15)",
                line=dict(color="rgba(255,255,255,0)"),
                name="90% Confidence Band",
            )
        )
    fig.update_layout(
        title="Historical Demand vs ML Forecast",
        xaxis_title="Date",
        yaxis_title="Units Demanded",
        height=390,
        template="plotly_dark",
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
    )
    st.plotly_chart(fig, use_container_width=True)

    # Model Comparison & Feature Importances
    col_m1, col_m2 = st.columns(2)
    with col_m1:
        st.subheader("Model Validation Comparison (Chronological Holdout)")
        all_metrics = data.get("all_model_metrics", {})
        if all_metrics:
            comp_rows = [{"Model": k, **v} for k, v in all_metrics.items()]
            st.dataframe(pd.DataFrame(comp_rows), use_container_width=True, hide_index=True)
        else:
            st.info("Train models via `python -m ml.train` to view full comparison metrics.")

    with col_m2:
        st.subheader("Feature Importances")
        fi = data.get("feature_importances", {})
        if fi:
            fi_df = pd.DataFrame(
                [{"Feature": k, "Importance": v} for k, v in fi.items()]
            ).sort_values("Importance", ascending=True)
            fig_fi = px.bar(fi_df, x="Importance", y="Feature", orientation="h", template="plotly_dark")
            fig_fi.update_layout(
                height=320,
                margin=dict(l=10, r=10, t=10, b=10),
                paper_bgcolor="rgba(0,0,0,0)",
                plot_bgcolor="rgba(0,0,0,0)",
            )
            st.plotly_chart(fig_fi, use_container_width=True)
