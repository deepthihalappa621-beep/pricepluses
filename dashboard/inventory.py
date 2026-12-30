"""Inventory Management page: low-stock, overstock, stockout risk, and reorder actions."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from database.db import session_scope
from services.inventory_service import InventoryService
from utils.helpers import format_currency
from utils.validators import ValidationError


def render(user: dict) -> None:
    st.markdown("## Inventory Intelligence & Stockout Risk")

    with session_scope() as db:
        summary = InventoryService.get_inventory_summary(db)

    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric("Total Units", f"{summary['total_units']:,}")
    k2.metric("Cost Value", format_currency(summary["inventory_cost_value"]))
    k3.metric("Low-Stock SKUs", f"{summary['low_stock_count']:,}")
    k4.metric("Out-of-Stock SKUs", f"{summary['out_of_stock_count']:,}")
    k5.metric("Overstock SKUs", f"{summary['overstock_count']:,}")

    st.divider()
    f1, f2, f3, f4 = st.columns([1.4, 1.2, 1.5, 0.9])
    filter_type = f1.selectbox(
        "Stock Filter",
        ["all", "low_stock", "out_of_stock", "overstock", "at_risk"],
        format_func=lambda x: {
            "all": "All Inventory",
            "low_stock": "Low Stock",
            "out_of_stock": "Out of Stock",
            "overstock": "Overstock",
            "at_risk": "At Risk (Low + Out)",
        }[x],
    )
    warehouse = f2.selectbox(
        "Warehouse",
        ["All", "WH-North", "WH-South", "WH-East", "WH-West", "WH-Central"],
    )
    search = f3.text_input("Search ID / Name", key="inv_search")
    page = int(f4.number_input("Page", min_value=1, value=1, step=1, key="inv_page"))

    with session_scope() as db:
        inv_res = InventoryService.list_inventory(
            db,
            page=page,
            page_size=25,
            filter_type=filter_type,
            warehouse=warehouse,
            search=search or None,
        )
        slow_items = InventoryService.get_slow_moving_products(db, limit=20)

    st.caption(f"Page {inv_res['page']} of {inv_res['total_pages']} ({inv_res['total']:,} SKUs)")
    inv_df = pd.DataFrame(inv_res["items"])
    if not inv_df.empty:
        st.dataframe(inv_df, use_container_width=True, hide_index=True)

    tab_update, tab_slow = st.tabs(["Update Warehouse Stock", "Slow-Moving Products"])
    with tab_update:
        if user.get("role") not in {"admin", "analyst"}:
            st.info("Sign in as `admin` or `analyst` to modify stock counts.")
        else:
            with st.form("inv_update_form"):
                uc1, uc2, uc3 = st.columns(3)
                u_pid = uc1.text_input("Product ID", value="PRD-000001")
                u_stock = uc2.number_input("New Available Stock", min_value=0, value=50, step=1)
                u_wh = uc3.selectbox(
                    "Warehouse",
                    ["WH-North", "WH-South", "WH-East", "WH-West", "WH-Central"],
                )
                if st.form_submit_button("Update Stock", type="primary"):
                    try:
                        with session_scope() as db:
                            updated = InventoryService.update_stock(
                                db, u_pid.strip(), int(u_stock), warehouse_location=u_wh
                            )
                        st.success(
                            f"Updated `{u_pid}` stock to {updated['available_stock']} "
                            f"({updated['stockout_risk']})."
                        )
                    except (ValidationError, LookupError) as exc:
                        st.error(str(exc))

    with tab_slow:
        st.caption("High-stock products with minimal sales velocity over the past 30 days.")
        if slow_items:
            st.dataframe(pd.DataFrame(slow_items), use_container_width=True, hide_index=True)
        else:
            st.info("No slow-moving overstock items flagged.")
