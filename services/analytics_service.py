"""Business analytics, demand forecast serving, customer segmentation, and PDF/CSV reports."""

from __future__ import annotations

import io
from datetime import timedelta
from typing import Any

import numpy as np
import pandas as pd
from fpdf import FPDF
from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from config import get_runtime_config, settings
from database.models import (
    Alert,
    CompetitorPrice,
    CustomerEvent,
    Forecast,
    PriceHistory,
    PricingRecommendation,
    Product,
    Sale,
)
from ml.demand_forecasting import predict_demand_horizon
from ml.model_loader import get_model_for_preference
from utils.helpers import round_price, utc_now


class AnalyticsService:
    """Provides high-speed aggregated analytics, segmentation, forecasts, and report exports."""

    @staticmethod
    def get_overview_metrics(db: Session) -> dict[str, Any]:
        """Compute executive KPIs and trend charts across the 50,000+ product marketplace."""
        now = utc_now()
        today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)

        total_products = int(db.execute(select(func.count(Product.product_id))).scalar() or 0)
        avg_price = float(
            db.execute(select(func.coalesce(func.avg(Product.selling_price), 0.0))).scalar()
            or 0.0
        )
        low_stock_count = int(
            db.execute(
                select(func.count(Product.product_id)).where(
                    Product.stock_quantity > 0,
                    Product.stock_quantity <= Product.reorder_level,
                )
            ).scalar()
            or 0
        )
        out_of_stock_count = int(
            db.execute(
                select(func.count(Product.product_id)).where(Product.stock_quantity == 0)
            ).scalar()
            or 0
        )
        overstock_count = int(
            db.execute(
                select(func.count(Product.product_id)).where(
                    Product.stock_quantity >= Product.reorder_level * settings.overstock_multiplier
                )
            ).scalar()
            or 0
        )
        price_changes_today = int(
            db.execute(
                select(func.count(PriceHistory.history_id)).where(
                    PriceHistory.timestamp >= today_start
                )
            ).scalar()
            or 0
        )
        open_alerts = int(
            db.execute(select(func.count(Alert.alert_id)).where(Alert.status == "open")).scalar()
            or 0
        )

        # Aggregate sales revenue & estimated gross profit
        sales_agg = db.execute(
            select(
                func.coalesce(func.sum(Sale.quantity), 0),
                func.coalesce(func.sum(Sale.quantity * Sale.selling_price), 0.0),
                func.coalesce(
                    func.sum(Sale.quantity * (Sale.selling_price - Product.cost_price)), 0.0
                ),
            ).join(Product, Sale.product_id == Product.product_id)
        ).one()

        total_units_sold = int(sales_agg[0] or 0)
        total_revenue = float(sales_agg[1] or 0.0)
        est_gross_profit = float(sales_agg[2] or 0.0)

        # Daily revenue & units trend (last 90 days)
        since_90d = now - timedelta(days=90)
        trend_rows = db.execute(
            select(
                func.date(Sale.sale_date).label("day"),
                func.sum(Sale.quantity).label("units"),
                func.sum(Sale.quantity * Sale.selling_price).label("revenue"),
            )
            .where(Sale.sale_date >= since_90d)
            .group_by(func.date(Sale.sale_date))
            .order_by(func.date(Sale.sale_date).asc())
        ).all()

        trends = [
            {
                "date": str(day),
                "units_sold": int(units or 0),
                "revenue": round_price(rev or 0.0),
            }
            for day, units, rev in trend_rows
        ]

        # Category distribution
        cat_rows = db.execute(
            select(
                Product.category,
                func.count(Product.product_id),
                func.avg(Product.selling_price),
            )
            .group_by(Product.category)
            .order_by(desc(func.count(Product.product_id)))
        ).all()
        categories = [
            {
                "category": cat,
                "product_count": int(cnt),
                "avg_price": round_price(avg_p or 0.0),
            }
            for cat, cnt, avg_p in cat_rows
        ]

        # Top-selling products
        top_rows = db.execute(
            select(
                Product.product_id,
                Product.product_name,
                Product.category,
                func.sum(Sale.quantity).label("units"),
                func.sum(Sale.quantity * Sale.selling_price).label("revenue"),
            )
            .join(Sale, Product.product_id == Sale.product_id)
            .group_by(Product.product_id, Product.product_name, Product.category)
            .order_by(desc(func.sum(Sale.quantity * Sale.selling_price)))
            .limit(10)
        ).all()
        top_products = [
            {
                "product_id": pid,
                "product_name": pname,
                "category": cat,
                "units_sold": int(u or 0),
                "revenue": round_price(r or 0.0),
            }
            for pid, pname, cat, u, r in top_rows
        ]

        # Pricing recommendations summary
        rec_stats = db.execute(
            select(PricingRecommendation.status, func.count(PricingRecommendation.recommendation_id))
            .group_by(PricingRecommendation.status)
        ).all()
        rec_summary = {status: int(cnt) for status, cnt in rec_stats}

        return {
            "total_products": total_products,
            "total_sales_units": total_units_sold,
            "total_revenue": round_price(total_revenue),
            "estimated_gross_profit": round_price(est_gross_profit),
            "average_selling_price": round_price(avg_price),
            "products_at_risk": low_stock_count + out_of_stock_count,
            "low_stock_products": low_stock_count,
            "out_of_stock_products": out_of_stock_count,
            "overstock_products": overstock_count,
            "price_changes_today": price_changes_today,
            "open_alerts": open_alerts,
            "trends": trends,
            "category_distribution": categories,
            "top_selling_products": top_products,
            "recommendation_summary": rec_summary,
        }

    @staticmethod
    def get_customer_segmentation(db: Session, max_customers: int = 15000) -> dict[str, Any]:
        """Segment customers cleanly for aggregate analytics (never individualized pricing)."""
        now = utc_now()
        rows = db.execute(
            select(
                Sale.customer_id,
                func.count(Sale.sale_id).label("orders"),
                func.sum(Sale.quantity * Sale.selling_price).label("total_spend"),
                func.max(Sale.sale_date).label("last_order"),
                func.min(Sale.sale_date).label("first_order"),
                func.avg(Sale.selling_price / Product.maximum_price).label("price_ratio"),
            )
            .join(Product, Sale.product_id == Product.product_id)
            .group_by(Sale.customer_id)
            .limit(max_customers)
        ).all()

        if not rows:
            return {"segments": [], "total_customers": 0}

        df = pd.DataFrame(
            rows,
            columns=["customer_id", "orders", "total_spend", "last_order", "first_order", "price_ratio"],
        )
        df["last_order"] = pd.to_datetime(df["last_order"])
        df["first_order"] = pd.to_datetime(df["first_order"])
        df["recency_days"] = (now - df["last_order"]).dt.days
        df["tenure_days"] = (now - df["first_order"]).dt.days

        spend_75 = float(df["total_spend"].quantile(0.75))

        def _assign_segment(row: pd.Series) -> str:
            if row["recency_days"] > 90:
                return "Inactive Customers"
            if row["total_spend"] >= spend_75 and row["orders"] >= 4:
                return "High-Value Customers"
            if row["tenure_days"] <= 30 and row["orders"] <= 2:
                return "New Customers"
            if row["price_ratio"] < 0.62:
                return "Discount-Oriented Customers"
            return "Regular Customers"

        df["segment"] = df.apply(_assign_segment, axis=1)
        summary = (
            df.groupby("segment", as_index=False)
            .agg(
                customer_count=("customer_id", "count"),
                avg_spend=("total_spend", "mean"),
                avg_orders=("orders", "mean"),
                total_revenue=("total_spend", "sum"),
            )
            .sort_values("total_revenue", ascending=False)
        )
        segments = [
            {
                "segment": row.segment,
                "customer_count": int(row.customer_count),
                "avg_spend": round_price(row.avg_spend),
                "avg_orders": round(float(row.avg_orders), 2),
                "total_revenue": round_price(row.total_revenue),
            }
            for row in summary.itertuples(index=False)
        ]
        return {"segments": segments, "total_customers": int(len(df))}

    @staticmethod
    def get_product_forecast(
        db: Session, product_id: str, horizon_days: int = 14, persist: bool = True
    ) -> dict[str, Any]:
        """Return historical daily sales + ML multi-day forecast with confidence intervals."""
        product = db.get(Product, product_id)
        if product is None:
            raise LookupError(f"Product '{product_id}' not found.")

        sales_rows = db.execute(
            select(func.date(Sale.sale_date).label("day"), func.sum(Sale.quantity).label("qty"))
            .where(Sale.product_id == product_id)
            .group_by(func.date(Sale.sale_date))
            .order_by(func.date(Sale.sale_date).asc())
        ).all()

        history = [{"date": str(d), "actual_demand": int(q or 0)} for d, q in sales_rows]
        recent_vals = [float(h["actual_demand"]) for h in history[-14:]]

        comp_avg = db.execute(
            select(func.avg(CompetitorPrice.competitor_price)).where(
                CompetitorPrice.product_id == product_id
            )
        ).scalar()
        comp_price = float(comp_avg) if comp_avg else float(product.selling_price)

        cfg = get_runtime_config()
        model_pref = str(cfg.get("forecasting_model", "xgboost"))
        model, encoder, info = get_model_for_preference(model_pref)

        insufficient_warning = None
        if len(history) < 5:
            insufficient_warning = (
                f"Only {len(history)} historical sale day(s) observed for {product_id}; "
                "forecast confidence is low."
            )

        if model is None:
            # Graceful fallback if model not yet trained
            avg_val = float(np.mean(recent_vals)) if recent_vals else 1.5
            now = utc_now()
            forecast_rows = [
                {
                    "forecast_date": (now + timedelta(days=i)).strftime("%Y-%m-%d"),
                    "predicted_demand": round(avg_val, 2),
                    "confidence_lower": round(max(0.0, avg_val * 0.6), 2),
                    "confidence_upper": round(avg_val * 1.4, 2),
                }
                for i in range(1, horizon_days + 1)
            ]
            model_version = "moving-average-fallback"
            metrics = {}
        else:
            res_std = float(info.get("metrics", {}).get("residual_std", 1.0))
            forecast_rows = predict_demand_horizon(
                model=model,
                encoder=encoder,
                selling_price=float(product.selling_price),
                competitor_avg_price=comp_price,
                stock_quantity=int(product.stock_quantity),
                category=product.category,
                recent_daily_demands=recent_vals,
                horizon_days=horizon_days,
                residual_std=res_std,
            )
            model_version = str(info.get("model_name", "xgboost"))
            metrics = info.get("metrics", {})

            if persist:
                for pt in forecast_rows:
                    db.add(
                        Forecast(
                            product_id=product_id,
                            predicted_demand=pt["predicted_demand"],
                            forecast_date=pd.to_datetime(pt["forecast_date"]).to_pydatetime(),
                            model_version=model_version,
                            confidence_lower=pt["confidence_lower"],
                            confidence_upper=pt["confidence_upper"],
                        )
                    )
                db.commit()

        return {
            "product_id": product.product_id,
            "product_name": product.product_name,
            "category": product.category,
            "model_version": model_version,
            "model_metrics": metrics,
            "all_model_metrics": info.get("all_metrics", {}),
            "feature_importances": info.get("feature_importances", {}),
            "insufficient_data_warning": insufficient_warning,
            "history": history,
            "forecast": forecast_rows,
        }

    @staticmethod
    def build_report_dataframe(db: Session, report_type: str, limit: int = 500) -> pd.DataFrame:
        """Build structured tabular DataFrame for CSV/PDF export."""
        rtype = report_type.lower()
        if rtype == "revenue":
            rows = db.execute(
                select(
                    func.date(Sale.sale_date).label("Date"),
                    func.count(Sale.sale_id).label("Orders"),
                    func.sum(Sale.quantity).label("Units_Sold"),
                    func.round(func.sum(Sale.quantity * Sale.selling_price), 2).label("Revenue"),
                )
                .group_by(func.date(Sale.sale_date))
                .order_by(desc(func.date(Sale.sale_date)))
                .limit(limit)
            ).all()
            return pd.DataFrame(rows, columns=["Date", "Orders", "Units_Sold", "Revenue"])

        if rtype == "profit":
            rows = db.execute(
                select(
                    Product.category.label("Category"),
                    func.sum(Sale.quantity).label("Units_Sold"),
                    func.round(func.sum(Sale.quantity * Sale.selling_price), 2).label("Revenue"),
                    func.round(
                        func.sum(Sale.quantity * (Sale.selling_price - Product.cost_price)), 2
                    ).label("Gross_Profit"),
                )
                .join(Sale, Product.product_id == Sale.product_id)
                .group_by(Product.category)
                .order_by(desc("Gross_Profit"))
            ).all()
            return pd.DataFrame(rows, columns=["Category", "Units_Sold", "Revenue", "Gross_Profit"])

        if rtype == "inventory":
            rows = db.execute(
                select(
                    Product.product_id,
                    Product.product_name,
                    Product.category,
                    Product.stock_quantity,
                    Product.reorder_level,
                    Product.status,
                    func.round(Product.stock_quantity * Product.cost_price, 2).label("Cost_Value"),
                )
                .order_by(Product.stock_quantity.asc())
                .limit(limit)
            ).all()
            return pd.DataFrame(
                rows,
                columns=[
                    "Product_ID",
                    "Product_Name",
                    "Category",
                    "Stock_Quantity",
                    "Reorder_Level",
                    "Status",
                    "Cost_Value",
                ],
            )

        if rtype == "price_changes":
            rows = db.execute(
                select(
                    PriceHistory.product_id,
                    PriceHistory.old_price,
                    PriceHistory.new_price,
                    PriceHistory.changed_by,
                    PriceHistory.change_reason,
                    PriceHistory.timestamp,
                )
                .order_by(desc(PriceHistory.timestamp))
                .limit(limit)
            ).all()
            return pd.DataFrame(
                rows,
                columns=[
                    "Product_ID",
                    "Old_Price",
                    "New_Price",
                    "Changed_By",
                    "Reason",
                    "Timestamp",
                ],
            )

        # Default: product_performance
        rows = db.execute(
            select(
                Product.product_id,
                Product.product_name,
                Product.category,
                Product.selling_price,
                func.coalesce(func.sum(Sale.quantity), 0).label("Units_Sold"),
                func.round(func.coalesce(func.sum(Sale.quantity * Sale.selling_price), 0.0), 2).label(
                    "Total_Revenue"
                ),
            )
            .outerjoin(Sale, Product.product_id == Sale.product_id)
            .group_by(
                Product.product_id, Product.product_name, Product.category, Product.selling_price
            )
            .order_by(desc("Total_Revenue"))
            .limit(limit)
        ).all()
        return pd.DataFrame(
            rows,
            columns=[
                "Product_ID",
                "Product_Name",
                "Category",
                "Selling_Price",
                "Units_Sold",
                "Total_Revenue",
            ],
        )

    @staticmethod
    def dataframe_to_pdf_bytes(df: pd.DataFrame, title: str) -> bytes:
        """Render a clean tabular PDF report using fpdf2."""
        pdf = FPDF(orientation="L", unit="mm", format="A4")
        pdf.set_auto_page_break(auto=True, margin=12)
        pdf.add_page()
        pdf.set_font("Helvetica", "B", 14)
        pdf.cell(0, 10, f"PricePulse Report - {title}", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", "", 9)
        pdf.cell(
            0,
            6,
            f"Generated UTC: {utc_now().strftime('%Y-%m-%d %H:%M:%S')} | Rows: {len(df)}",
            new_x="LMARGIN",
            new_y="NEXT",
        )
        pdf.ln(3)

        if df.empty:
            pdf.cell(0, 8, "No records matched the report criteria.")
            return bytes(pdf.output())

        cols = list(df.columns)[:7]
        usable_w = 270.0
        col_w = usable_w / len(cols)

        pdf.set_font("Helvetica", "B", 8)
        for col in cols:
            pdf.cell(col_w, 7, str(col)[:24], border=1)
        pdf.ln()

        pdf.set_font("Helvetica", "", 8)
        for row in df[cols].head(120).itertuples(index=False):
            for val in row:
                txt = str(val).encode("latin-1", "replace").decode("latin-1")[:26]
                pdf.cell(col_w, 6, txt, border=1)
            pdf.ln()

        return bytes(pdf.output())
