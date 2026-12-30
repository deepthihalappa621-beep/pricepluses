"""Reports page: generate and export Revenue, Profit, Inventory, Performance & Price Change CSV/PDF."""

from __future__ import annotations

import streamlit as st

from database.db import session_scope
from services.analytics_service import AnalyticsService


def render() -> None:
    st.markdown("## Business & Pricing Reports")
    st.caption("Preview and download operational reports in CSV or PDF format.")

    c1, c2 = st.columns([2, 1])
    report_type = c1.selectbox(
        "Report Type",
        ["revenue", "profit", "product_performance", "inventory", "price_changes"],
        format_func=lambda r: {
            "revenue": "Revenue Report (Daily)",
            "profit": "Profit Report (By Category)",
            "product_performance": "Product Performance Report (Top 500)",
            "inventory": "Inventory Health Report (Lowest Stock First)",
            "price_changes": "Price Change Audit Trail Report",
        }[r],
    )
    row_limit = c2.slider("Max Rows", min_value=50, max_value=1000, value=250, step=50)

    with session_scope() as db:
        df = AnalyticsService.build_report_dataframe(db, report_type=report_type, limit=row_limit)

    st.dataframe(df, use_container_width=True, hide_index=True)

    d1, d2, _ = st.columns([1, 1, 3])
    csv_data = df.to_csv(index=False).encode("utf-8")
    d1.download_button(
        label="Download CSV",
        data=csv_data,
        file_name=f"pricepulse_{report_type}.csv",
        mime="text/csv",
        type="primary",
    )

    pdf_bytes = AnalyticsService.dataframe_to_pdf_bytes(
        df, title=report_type.replace("_", " ").title()
    )
    d2.download_button(
        label="Download PDF",
        data=pdf_bytes,
        file_name=f"pricepulse_{report_type}.pdf",
        mime="application/pdf",
    )
