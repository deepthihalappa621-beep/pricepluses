"""Product Management page: paginated 50,000+ catalog browser, search, and CRUD."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from database.db import session_scope
from services.product_service import ProductService
from utils.validators import VALID_CATEGORIES, VALID_STATUSES, ValidationError


def render(user: dict) -> None:
    st.markdown("## Product Catalog Management (50,000+ SKUs)")
    is_editor = user.get("role") in {"admin", "analyst"}
    is_admin = user.get("role") == "admin"

    # Filters Bar
    f1, f2, f3, f4, f5 = st.columns([2.2, 1.3, 1.0, 1.0, 1.0])
    search_term = f1.text_input("Search ID, Name, or Brand", placeholder="e.g. PRD-000001 or Headphones")
    category_filter = f2.selectbox("Category", ["All"] + sorted(VALID_CATEGORIES))
    status_filter = f3.selectbox("Status", ["All"] + sorted(VALID_STATUSES))
    min_price = f4.number_input("Min Price ($)", min_value=0.0, value=0.0, step=5.0)
    max_price = f5.number_input("Max Price ($)", min_value=0.0, value=5000.0, step=25.0)

    p_col1, p_col2, _ = st.columns([1, 1, 3])
    page_size = p_col1.selectbox("Rows per page", [25, 50, 100], index=0)
    page_num = int(p_col2.number_input("Page", min_value=1, value=1, step=1))

    with session_scope() as db:
        result = ProductService.list_products(
            db=db,
            page=page_num,
            page_size=page_size,
            search=search_term or None,
            category=category_filter,
            status=status_filter,
            min_price=min_price if min_price > 0 else None,
            max_price=max_price if max_price < 5000.0 else None,
        )

    st.caption(
        f"Showing page {result['page']} of {result['total_pages']} "
        f"({result['total']:,} matching products)"
    )

    items_df = pd.DataFrame(result["items"])
    if not items_df.empty:
        display_cols = [
            "product_id",
            "product_name",
            "category",
            "brand",
            "cost_price",
            "selling_price",
            "minimum_price",
            "maximum_price",
            "stock_quantity",
            "reorder_level",
            "status",
            "gross_margin_pct",
        ]
        st.dataframe(items_df[display_cols], use_container_width=True, hide_index=True)
    else:
        st.warning("No products matched your filters.")

    st.divider()
    tab_details, tab_add, tab_edit, tab_delete = st.tabs(
        ["View Product Details", "Add Product", "Edit Product", "Delete Product"]
    )

    with tab_details:
        detail_id = st.text_input("Enter Product ID to Inspect", value="PRD-000001", key="detail_pid")
        if detail_id:
            with session_scope() as db:
                prod = ProductService.get_product(db, detail_id.strip())
                if prod:
                    st.json(ProductService.to_dict(prod))
                else:
                    st.info("Product ID not found.")

    with tab_add:
        if not is_editor:
            st.info("Sign in as `admin` or `analyst` in the sidebar to add products.")
        else:
            with st.form("add_product_form"):
                c1, c2, c3 = st.columns(3)
                new_id = c1.text_input("Product ID", placeholder="PRD-NEW-001")
                new_name = c2.text_input("Product Name")
                new_brand = c3.text_input("Brand")

                c4, c5, c6, c7 = st.columns(4)
                new_cat = c4.selectbox("Category", sorted(VALID_CATEGORIES), key="add_cat")
                new_cost = c5.number_input("Cost Price ($)", min_value=0.01, value=25.0)
                new_sell = c6.number_input("Selling Price ($)", min_value=0.01, value=45.0)
                new_min = c7.number_input("Minimum Price ($)", min_value=0.01, value=30.0)

                c8, c9, c10 = st.columns(3)
                new_max = c8.number_input("Maximum Price ($)", min_value=0.01, value=75.0)
                new_stock = c9.number_input("Stock Quantity", min_value=0, value=50, step=1)
                new_reorder = c10.number_input("Reorder Level", min_value=0, value=10, step=1)

                submitted = st.form_submit_button("Create Product", type="primary")
                if submitted:
                    try:
                        with session_scope() as db:
                            ProductService.create_product(
                                db,
                                {
                                    "product_id": new_id,
                                    "product_name": new_name,
                                    "category": new_cat,
                                    "brand": new_brand,
                                    "cost_price": new_cost,
                                    "selling_price": new_sell,
                                    "minimum_price": new_min,
                                    "maximum_price": new_max,
                                    "stock_quantity": new_stock,
                                    "reorder_level": new_reorder,
                                },
                                actor=user["username"],
                            )
                        st.success(f"Product `{new_id}` created successfully!")
                    except ValidationError as exc:
                        st.error(f"Validation failed: {exc}")

    with tab_edit:
        if not is_editor:
            st.info("Sign in as `admin` or `analyst` in the sidebar to edit products.")
        else:
            edit_pid = st.text_input("Product ID to Edit", value="PRD-000001", key="edit_pid_inp")
            with session_scope() as db:
                existing_obj = ProductService.get_product(db, edit_pid.strip()) if edit_pid else None
                existing = ProductService.to_dict(existing_obj) if existing_obj else None
            if existing:
                with st.form("edit_product_form"):
                    ec1, ec2 = st.columns(2)
                    e_name = ec1.text_input("Product Name", value=existing["product_name"])
                    e_price = ec2.number_input(
                        "Selling Price ($)",
                        min_value=0.01,
                        value=float(existing["selling_price"]),
                    )
                    ec3, ec4, ec5 = st.columns(3)
                    e_min = ec3.number_input(
                        "Minimum Price ($)",
                        min_value=0.01,
                        value=float(existing["minimum_price"]),
                    )
                    e_max = ec4.number_input(
                        "Maximum Price ($)",
                        min_value=0.01,
                        value=float(existing["maximum_price"]),
                    )
                    e_stock = ec5.number_input(
                        "Stock Quantity",
                        min_value=0,
                        value=int(existing["stock_quantity"]),
                        step=1,
                    )
                    e_reason = st.text_input("Reason for Edit", value="Catalog update via dashboard")
                    save_btn = st.form_submit_button("Save Changes", type="primary")
                    if save_btn:
                        try:
                            with session_scope() as db:
                                ProductService.update_product(
                                    db,
                                    edit_pid.strip(),
                                    {
                                        "product_name": e_name,
                                        "selling_price": e_price,
                                        "minimum_price": e_min,
                                        "maximum_price": e_max,
                                        "stock_quantity": e_stock,
                                        "change_reason": e_reason,
                                    },
                                    actor=user["username"],
                                )
                            st.success(f"Updated `{edit_pid}`.")
                        except (ValidationError, LookupError) as exc:
                            st.error(str(exc))
            else:
                st.info("Enter a valid Product ID above to edit.")

    with tab_delete:
        if not is_admin:
            st.info("Only `admin` users can delete products.")
        else:
            del_pid = st.text_input("Product ID to Delete", key="del_pid_inp")
            confirm_del = st.checkbox("I confirm permanent deletion of this product and its history.")
            if st.button("Delete Product", type="secondary", disabled=not (del_pid and confirm_del)):
                with session_scope() as db:
                    ok = ProductService.delete_product(db, del_pid.strip(), actor=user["username"])
                if ok:
                    st.success(f"Deleted `{del_pid}`.")
                else:
                    st.error(f"Product `{del_pid}` not found.")
