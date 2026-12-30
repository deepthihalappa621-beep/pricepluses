"""Pricing optimization workflow, recommendation persistence, and approval service."""

from __future__ import annotations

from datetime import timedelta
from typing import Any, Optional

import pandas as pd
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from config import get_runtime_config, settings
from database.models import (
    CompetitorPrice,
    PriceHistory,
    PricingRecommendation,
    Product,
    Sale,
)
from ml.competitor_analysis import analyze_competitor_quotes
from ml.model_loader import get_model_for_preference
from ml.price_elasticity import estimate_price_elasticity
from ml.pricing_optimizer import optimize_product_price
from utils.helpers import round_price, utc_now
from utils.logger import get_logger, get_pricing_logger
from utils.validators import ValidationError, validate_price_change_bounds

logger = get_logger("pricepulse.pricing_service")
pricing_logger = get_pricing_logger()


class PricingService:
    """Orchestrates ML elasticity, demand forecast, optimization, and approvals."""

    @staticmethod
    def calculate_recommendation(
        db: Session,
        product_id: str,
        objective: Optional[str] = None,
        flash_sale_surge_ratio: float = 1.0,
        is_flash_sale: bool = False,
        actor: str = "system",
    ) -> dict[str, Any]:
        """Compute, validate, persist, and optionally auto-apply an optimal price."""
        product = db.get(Product, product_id)
        if product is None:
            raise LookupError(f"Product '{product_id}' not found.")

        runtime_cfg = get_runtime_config()
        chosen_obj = (objective or runtime_cfg.get("optimization_objective") or "profit").lower()
        if chosen_obj not in {"profit", "revenue"}:
            chosen_obj = "profit"

        # Fetch historical sales for elasticity & demand lag
        sales_rows = db.execute(
            select(Sale.sale_date, Sale.quantity, Sale.selling_price)
            .where(Sale.product_id == product_id)
            .order_by(Sale.sale_date.asc())
        ).all()
        sales_df = pd.DataFrame(
            sales_rows, columns=["sale_date", "quantity", "selling_price"]
        )

        elasticity_info = estimate_price_elasticity(sales_df, category=product.category)

        # Build recent daily demand list
        if not sales_df.empty:
            sales_df["day"] = pd.to_datetime(sales_df["sale_date"]).dt.date
            daily = sales_df.groupby("day")["quantity"].sum().sort_index()
            recent_demands = [float(v) for v in daily.tail(14).tolist()]
        else:
            recent_demands = [1.5]

        # Competitor quotes
        comp_rows = db.execute(
            select(
                CompetitorPrice.competitor_name,
                CompetitorPrice.competitor_price,
                CompetitorPrice.recorded_at,
            ).where(CompetitorPrice.product_id == product_id)
        ).all()
        comp_df = pd.DataFrame(
            comp_rows, columns=["competitor_name", "competitor_price", "recorded_at"]
        )
        comp_info = analyze_competitor_quotes(float(product.selling_price), comp_df)

        model_pref = str(runtime_cfg.get("forecasting_model", "xgboost"))
        model, encoder, _ = get_model_for_preference(model_pref)

        opt = optimize_product_price(
            product={
                "product_id": product.product_id,
                "selling_price": float(product.selling_price),
                "cost_price": float(product.cost_price),
                "minimum_price": float(product.minimum_price),
                "maximum_price": float(product.maximum_price),
                "stock_quantity": int(product.stock_quantity),
                "reorder_level": int(product.reorder_level),
                "category": product.category,
                "status": product.status,
            },
            competitor_avg_price=comp_info["competitor_avg_price"],
            elasticity=elasticity_info["elasticity"],
            recent_daily_demands=recent_demands,
            model=model,
            encoder=encoder,
            objective=chosen_obj,
            min_profit_margin=float(runtime_cfg.get("min_profit_margin", 0.12)),
            max_increase_pct=float(runtime_cfg.get("max_price_increase_pct", 0.20)),
            max_decrease_pct=float(runtime_cfg.get("max_price_decrease_pct", 0.20)),
            overstock_multiplier=settings.overstock_multiplier,
            flash_sale_surge_ratio=flash_sale_surge_ratio,
        )

        now = utc_now()
        expires_at = (
            now + timedelta(hours=settings.flash_sale_expiry_hours)
            if is_flash_sale
            else None
        )
        auto_approve = bool(runtime_cfg.get("auto_approve_pricing", False))

        rec = PricingRecommendation(
            product_id=product_id,
            current_price=opt["current_price"],
            recommended_price=opt["recommended_price"],
            competitor_avg_price=opt["competitor_avg_price"],
            predicted_demand=opt["predicted_demand"],
            expected_revenue=opt["expected_revenue"],
            expected_profit=opt["expected_profit"],
            price_elasticity=opt["price_elasticity"],
            objective=chosen_obj,
            reason=opt["reason"],
            status="pending",
            is_flash_sale=1 if is_flash_sale else 0,
            expires_at=expires_at,
            created_at=now,
        )
        db.add(rec)
        db.commit()
        db.refresh(rec)

        # Auto-apply only if admin enabled auto_approve AND guardrails pass AND price differs
        if auto_approve and opt["guardrails_passed"] and abs(
            opt["recommended_price"] - float(product.selling_price)
        ) >= 0.01:
            PricingService.approve_recommendation(
                db,
                product_id=product_id,
                recommendation_id=rec.recommendation_id,
                actor="auto_pricing_engine",
            )
            db.refresh(rec)

        return {
            "recommendation_id": rec.recommendation_id,
            "product_id": product.product_id,
            "product_name": product.product_name,
            "category": product.category,
            "status": rec.status,
            "is_flash_sale": bool(rec.is_flash_sale),
            "expires_at": rec.expires_at.isoformat() if rec.expires_at else None,
            "elasticity_details": elasticity_info,
            "competitor_details": comp_info,
            **opt,
        }

    @staticmethod
    def approve_recommendation(
        db: Session,
        product_id: str,
        recommendation_id: Optional[int] = None,
        override_price: Optional[float] = None,
        actor: str = "admin",
    ) -> dict[str, Any]:
        """Approve a pending recommendation (or custom validated price) and update product price."""
        product = db.get(Product, product_id)
        if product is None:
            raise LookupError(f"Product '{product_id}' not found.")

        if recommendation_id is not None:
            rec = db.get(PricingRecommendation, recommendation_id)
            if rec is None or rec.product_id != product_id:
                raise LookupError(f"Recommendation #{recommendation_id} not found for {product_id}.")
        else:
            rec = db.execute(
                select(PricingRecommendation)
                .where(
                    PricingRecommendation.product_id == product_id,
                    PricingRecommendation.status == "pending",
                )
                .order_by(desc(PricingRecommendation.created_at))
                .limit(1)
            ).scalar_one_or_none()

        target_price = round_price(
            override_price
            if override_price is not None
            else (rec.recommended_price if rec is not None else product.selling_price)
        )

        runtime_cfg = get_runtime_config()
        valid, msg = validate_price_change_bounds(
            current_price=float(product.selling_price),
            proposed_price=target_price,
            cost_price=float(product.cost_price),
            minimum_price=float(product.minimum_price),
            maximum_price=float(product.maximum_price),
            min_profit_margin=float(runtime_cfg.get("min_profit_margin", 0.12)),
            max_increase_pct=float(runtime_cfg.get("max_price_increase_pct", 0.20)),
            max_decrease_pct=float(runtime_cfg.get("max_price_decrease_pct", 0.20)),
        )
        if not valid:
            raise ValidationError(msg)

        now = utc_now()
        old_price = float(product.selling_price)
        product.selling_price = target_price
        product.updated_at = now

        reason = (
            rec.reason
            if rec is not None
            else f"Approved pricing update by {actor}"
        )
        db.add(
            PriceHistory(
                product_id=product_id,
                old_price=old_price,
                new_price=target_price,
                change_reason=reason,
                changed_by=actor,
                timestamp=now,
            )
        )

        if rec is not None:
            rec.status = "approved"
            rec.reviewed_by = actor
            rec.reviewed_at = now

        db.commit()
        pricing_logger.info(
            "APPROVED product=%s old=%.2f new=%.2f actor=%s rec_id=%s",
            product_id,
            old_price,
            target_price,
            actor,
            rec.recommendation_id if rec else "manual",
        )
        return {
            "product_id": product_id,
            "old_price": round_price(old_price),
            "new_price": target_price,
            "status": "approved",
            "approved_by": actor,
            "timestamp": now.isoformat(),
        }

    @staticmethod
    def reject_recommendation(
        db: Session,
        product_id: str,
        recommendation_id: Optional[int] = None,
        actor: str = "admin",
    ) -> dict[str, Any]:
        """Reject a pending pricing recommendation without altering product price."""
        if recommendation_id is not None:
            rec = db.get(PricingRecommendation, recommendation_id)
        else:
            rec = db.execute(
                select(PricingRecommendation)
                .where(
                    PricingRecommendation.product_id == product_id,
                    PricingRecommendation.status == "pending",
                )
                .order_by(desc(PricingRecommendation.created_at))
                .limit(1)
            ).scalar_one_or_none()

        if rec is None or rec.product_id != product_id:
            raise LookupError(f"No pending recommendation found for '{product_id}'.")

        now = utc_now()
        rec.status = "rejected"
        rec.reviewed_by = actor
        rec.reviewed_at = now
        db.commit()
        return {
            "product_id": product_id,
            "recommendation_id": rec.recommendation_id,
            "status": "rejected",
            "reviewed_by": actor,
        }

    @staticmethod
    def list_recommendations(
        db: Session, status: Optional[str] = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        """Return recent AI pricing recommendations joined with product names."""
        q = (
            select(PricingRecommendation, Product.product_name, Product.category)
            .join(Product, PricingRecommendation.product_id == Product.product_id)
            .order_by(desc(PricingRecommendation.created_at))
            .limit(limit)
        )
        if status and status != "All":
            q = q.where(PricingRecommendation.status == status)
        rows = db.execute(q).all()
        return [
            {
                "recommendation_id": r.recommendation_id,
                "product_id": r.product_id,
                "product_name": pname,
                "category": cat,
                "current_price": round_price(r.current_price),
                "recommended_price": round_price(r.recommended_price),
                "competitor_avg_price": round_price(r.competitor_avg_price)
                if r.competitor_avg_price
                else None,
                "predicted_demand": round(float(r.predicted_demand), 2),
                "expected_revenue": round_price(r.expected_revenue),
                "expected_profit": round_price(r.expected_profit),
                "price_elasticity": r.price_elasticity,
                "objective": r.objective,
                "reason": r.reason,
                "status": r.status,
                "is_flash_sale": bool(r.is_flash_sale),
                "expires_at": r.expires_at.isoformat() if r.expires_at else None,
                "created_at": r.created_at.isoformat() if r.created_at else None,
                "reviewed_by": r.reviewed_by,
            }
            for r, pname, cat in rows
        ]

    @staticmethod
    def get_price_history(db: Session, product_id: str, limit: int = 50) -> list[dict[str, Any]]:
        """Return chronological price change audit trail for a product."""
        rows = db.execute(
            select(PriceHistory)
            .where(PriceHistory.product_id == product_id)
            .order_by(desc(PriceHistory.timestamp))
            .limit(limit)
        ).scalars().all()
        return [
            {
                "history_id": h.history_id,
                "product_id": h.product_id,
                "old_price": round_price(h.old_price),
                "new_price": round_price(h.new_price),
                "change_reason": h.change_reason,
                "changed_by": h.changed_by,
                "timestamp": h.timestamp.isoformat() if h.timestamp else None,
            }
            for h in rows
        ]
