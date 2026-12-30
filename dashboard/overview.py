"""Dashboard Overview page: executive KPIs, trends, categories, and customer segments."""

from __future__ import annotations

import pandas as pd
import plotly.express as px
import streamlit as st

from database.db import session_scope
from services.analytics_service import AnalyticsService
from services.inventory_service import InventoryService
from utils.helpers import format_currency


@st.cache_data(ttl=45)
def _load_overview_cached() -> dict:
    with session_scope() as db:
        overview = AnalyticsService.get_overview_metrics(db)
        segments = AnalyticsService.get_customer_segmentation(db)
        inv_summary = InventoryService.get_inventory_summary(db)
    return {"overview": overview, "segments": segments, "inv_summary": inv_summary}


def render() -> None:
    st.markdown("## Executive Marketplace Overview")
    st.caption(
        "Real-time operational snapshot across 50,000+ products, historical sales, "
        "inventory health, and pricing actions."
    )

    if st.button("Refresh Overview Metrics", key="refresh_overview"):
        _load_overview_cached.clear()

    data = _load_overview_cached()
    ov = data["overview"]
    inv = data["inv_summary"]
    segs = data["segments"]

    # Primary KPI Row 1
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Total Products", f"{ov['total_products']:,}")
    c2.metric("Total Sales (Units)", f"{ov['total_sales_units']:,}")
    c3.metric("Total Revenue", format_currency(ov["total_revenue"]))
    c4.metric("Est. Gross Profit", format_currency(ov["estimated_gross_profit"]))
    c5.metric("Avg Selling Price", format_currency(ov["average_selling_price"]))

    # Secondary KPI Row 2
    d1, d2, d3, d4 = st.columns(4)
    d1.metric("Products at Risk", f"{ov['products_at_risk']:,}")
    d2.metric("Low-Stock Products", f"{ov['low_stock_products']:,}")
    d3.metric("Overstock Products", f"{ov['overstock_products']:,}")
    d4.metric("Price Changes Today", f"{ov['price_changes_today']:,}")

    st.divider()

    # Revenue & Sales Trend Charts
    trends_df = pd.DataFrame(ov["trends"])
    col_l, col_r = st.columns(2)
    with col_l:
        st.subheader("Revenue Trend (Last 90 Days)")
        if not trends_df.empty:
            fig_rev = px.area(
                trends_df,
                x="date",
                y="revenue",
                labels={"date": "Date", "revenue": "Revenue ($)"},
                color_discrete_sequence=["#38BDF8"],
                template="plotly_dark",
            )
            fig_rev.update_layout(
                height=340,
                margin=dict(l=10, r=10, t=20, b=10),
                paper_bgcolor="rgba(0,0,0,0)",
                plot_bgcolor="rgba(0,0,0,0)",
            )
            st.plotly_chart(fig_rev, use_container_width=True)
        else:
            st.info("No recent sales trend data available.")

    with col_r:
        st.subheader("Daily Units Sold Trend")
        if not trends_df.empty:
            fig_units = px.bar(
                trends_df,
                x="date",
                y="units_sold",
                labels={"date": "Date", "units_sold": "Units Sold"},
                color_discrete_sequence=["#10B981"],
                template="plotly_dark",
            )
            fig_units.update_layout(
                height=340,
                margin=dict(l=10, r=10, t=20, b=10),
                paper_bgcolor="rgba(0,0,0,0)",
                plot_bgcolor="rgba(0,0,0,0)",
            )
            st.plotly_chart(fig_units, use_container_width=True)

    # Category Distribution & Inventory Health
    col_a, col_b = st.columns(2)
    with col_a:
        st.subheader("Product Category Distribution")
        cat_df = pd.DataFrame(ov["category_distribution"])
        if not cat_df.empty:
            fig_cat = px.pie(
                cat_df,
                names="category",
                values="product_count",
                hole=0.5,
                color_discrete_sequence=px.colors.qualitative.Prism,
                template="plotly_dark",
            )
            fig_cat.update_layout(
                height=340,
                margin=dict(l=10, r=10, t=20, b=10),
                paper_bgcolor="rgba(0,0,0,0)",
                plot_bgcolor="rgba(0,0,0,0)",
            )
            st.plotly_chart(fig_cat, use_container_width=True)

    with col_b:
        st.subheader("Inventory Health Breakdown")
        inv_df = pd.DataFrame(
            [
                {"Status": "Healthy", "Count": inv["healthy_count"]},
                {"Status": "Overstock", "Count": inv["overstock_count"]},
                {"Status": "Low Stock", "Count": inv["low_stock_count"]},
                {"Status": "Out of Stock", "Count": inv["out_of_stock_count"]},
            ]
        )
        fig_inv = px.bar(
            inv_df,
            x="Status",
            y="Count",
            color="Status",
            template="plotly_dark",
            color_discrete_map={
                "Healthy": "#10B981",
                "Overstock": "#F59E0B",
                "Low Stock": "#F97316",
                "Out of Stock": "#EF4444",
            },
        )
        fig_inv.update_layout(
            height=340,
            showlegend=False,
            margin=dict(l=10, r=10, t=20, b=10),
            paper_bgcolor="rgba(0,0,0,0)",
            plot_bgcolor="rgba(0,0,0,0)",
        )
        st.plotly_chart(fig_inv, use_container_width=True)

    # Top Selling Products & Pricing Recommendation Performance
    col_t1, col_t2 = st.columns([3, 2])
    with col_t1:
        st.subheader("Top-Selling Products")
        top_df = pd.DataFrame(ov["top_selling_products"])
        if not top_df.empty:
            st.dataframe(top_df, use_container_width=True, hide_index=True)

    with col_t2:
        st.subheader("Pricing Decision Summary")
        rec_sum = ov.get("recommendation_summary", {})
        if rec_sum:
            rec_df = pd.DataFrame(
                [{"Status": k.title(), "Count": v} for k, v in rec_sum.items()]
            )
            fig_rec = px.pie(rec_df, names="Status", values="Count", hole=0.45, template="plotly_dark")
            fig_rec.update_layout(
                height=300,
                margin=dict(l=10, r=10, t=20, b=10),
                paper_bgcolor="rgba(0,0,0,0)",
                plot_bgcolor="rgba(0,0,0,0)",
            )
            st.plotly_chart(fig_rec, use_container_width=True)
        else:
            st.info(
                "No AI pricing recommendations generated yet. Open **AI Pricing Engine** to compute optimal prices."
            )

    # Aggregate Customer Segmentation Analytics
    st.subheader("Customer Segmentation Analytics (Aggregate Insights)")
    seg_df = pd.DataFrame(segs.get("segments", []))
    if not seg_df.empty:
        s_col1, s_col2 = st.columns([2, 3])
        with s_col1:
            fig_seg = px.bar(
                seg_df,
                x="segment",
                y="total_revenue",
                color="segment",
                template="plotly_dark",
                labels={"segment": "Customer Segment", "total_revenue": "Revenue ($)"},
            )
            fig_seg.update_layout(
                height=300,
                showlegend=False,
                margin=dict(l=10, r=10, t=20, b=10),
                paper_bgcolor="rgba(0,0,0,0)",
                plot_bgcolor="rgba(0,0,0,0)",
            )
            st.plotly_chart(fig_seg, use_container_width=True)
        with s_col2:
            st.dataframe(seg_df, use_container_width=True, hide_index=True)
        st.caption(
            "Ethical AI Notice: Customer segmentation is used exclusively for aggregate demand forecasting "
            "and catalog analytics — never for discriminatory or personalized user pricing."
        )
