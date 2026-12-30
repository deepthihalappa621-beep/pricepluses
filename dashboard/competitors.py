"""Competitor Intelligence page: price comparison, market positioning, and simulated feed sync."""

from __future__ import annotations

import pandas as pd
import plotly.express as px
import streamlit as st

from database.db import session_scope
from services.competitor_service import CompetitorService, SimulatedCompetitorAdapter
from utils.helpers import format_currency
from utils.validators import VALID_CATEGORIES


def render(user: dict) -> None:
    st.markdown("## Competitor Price Intelligence")
    st.caption(
        "Monitor competitor pricing across simulated external feeds (extensible to licensed partner APIs). "
        "Fallback to cached quotes ensures resilience if external APIs fail."
    )

    f1, f2, f3, f4 = st.columns([1.4, 1.4, 1.0, 1.2])
    pos_filter = f1.selectbox(
        "Market Position",
        ["all", "above", "below", "unusual_drop"],
        format_func=lambda x: {
            "all": "All Positioned Products",
            "above": "Priced Above Competitors (> +5%)",
            "below": "Priced Below Competitors (< -5%)",
            "unusual_drop": "Unusual Competitor Drops",
        }[x],
    )
    cat_filter = f2.selectbox("Category", ["All"] + sorted(VALID_CATEGORIES), key="comp_cat")
    page_num = int(f3.number_input("Page", min_value=1, value=1, step=1, key="comp_page"))
    sync_clicked = f4.button("Sync Simulated Feed", use_container_width=True)

    with session_scope() as db:
        listing = CompetitorService.list_market_positioning(
            db,
            page=page_num,
            page_size=25,
            position_filter=pos_filter,
            category=cat_filter,
        )
        if sync_clicked and listing["items"]:
            pids = [item["product_id"] for item in listing["items"][:15]]
            sync_res = CompetitorService.sync_competitor_feed(
                db, product_ids=pids, adapter=SimulatedCompetitorAdapter()
            )
            st.success(
                f"Synced {sync_res['synced_products']} products; "
                f"alerts generated: {sync_res['alerts_created']}."
            )
            listing = CompetitorService.list_market_positioning(
                db,
                page=page_num,
                page_size=25,
                position_filter=pos_filter,
                category=cat_filter,
            )

    st.caption(f"Page {listing['page']} of {listing['total_pages']} ({listing['total']:,} products)")
    df = pd.DataFrame(listing["items"])
    if not df.empty:
        st.dataframe(df, use_container_width=True, hide_index=True)

        fig = px.bar(
            df.head(15),
            x="product_id",
            y=["our_price", "competitor_avg_price", "competitor_min_price"],
            barmode="group",
            title="Price Comparison (Top 15 Displayed Products)",
            labels={"value": "Price ($)", "product_id": "Product ID"},
            template="plotly_dark",
        )
        fig.update_layout(
            height=340,
            paper_bgcolor="rgba(0,0,0,0)",
            plot_bgcolor="rgba(0,0,0,0)",
        )
        st.plotly_chart(fig, use_container_width=True)

    st.divider()
    st.subheader("Single Product Competitor Drill-Down")
    d_pid = st.text_input("Inspect Product ID", value="PRD-000001", key="comp_drill_pid").strip()
    if d_pid:
        try:
            with session_scope() as db:
                detail = CompetitorService.get_product_competitors(db, d_pid)
            c1, c2, c3, c4 = st.columns(4)
            c1.metric("Our Price", format_currency(detail["our_price"]))
            c2.metric("Competitor Avg", format_currency(detail["competitor_avg_price"]))
            c3.metric("Price Gap", f"{detail['price_gap_pct']:+.2f}%")
            c4.metric("Positioning", detail["positioning"])
            if detail.get("stale_warning"):
                st.warning(detail["stale_warning"])
            if detail["quotes"]:
                st.dataframe(pd.DataFrame(detail["quotes"]), use_container_width=True, hide_index=True)
        except LookupError as exc:
            st.error(str(exc))
