"""Alerting and Flash Sale / Demand Spike detection service."""

from __future__ import annotations

from datetime import timedelta
from typing import Any, Optional

from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from config import get_runtime_config, settings
from database.models import Alert, CompetitorPrice, CustomerEvent, Product, Sale
from services.pricing_service import PricingService
from utils.helpers import paginate_params, utc_now
from utils.logger import get_logger

logger = get_logger("pricepulse.alerts")


class AlertService:
    """Manages operational alerts and flash-sale anomaly detection."""

    @staticmethod
    def list_alerts(
        db: Session,
        page: int = 1,
        page_size: int = 50,
        status: Optional[str] = None,
        severity: Optional[str] = None,
        alert_type: Optional[str] = None,
    ) -> dict[str, Any]:
        """List paginated alerts ordered newest first."""
        safe_page, safe_size, offset = paginate_params(page, page_size)

        q = select(Alert, Product.product_name).join(
            Product, Alert.product_id == Product.product_id
        )
        cq = select(func.count(Alert.alert_id))

        filters = []
        if status and status != "All":
            filters.append(Alert.status == status)
        if severity and severity != "All":
            filters.append(Alert.severity == severity)
        if alert_type and alert_type != "All":
            filters.append(Alert.alert_type == alert_type)

        if filters:
            q = q.where(*filters)
            cq = cq.where(*filters)

        total = int(db.execute(cq).scalar() or 0)
        rows = db.execute(
            q.order_by(desc(Alert.created_at), desc(Alert.alert_id))
            .offset(offset)
            .limit(safe_size)
        ).all()

        return {
            "items": [
                {
                    "alert_id": a.alert_id,
                    "product_id": a.product_id,
                    "product_name": pname,
                    "alert_type": a.alert_type,
                    "message": a.message,
                    "severity": a.severity,
                    "status": a.status,
                    "created_at": a.created_at.isoformat() if a.created_at else None,
                }
                for a, pname in rows
            ],
            "total": total,
            "page": safe_page,
            "page_size": safe_size,
            "total_pages": max(1, (total + safe_size - 1) // safe_size),
        }

    @staticmethod
    def update_alert_status(db: Session, alert_id: int, new_status: str) -> dict[str, Any]:
        """Acknowledge or resolve an operational alert."""
        alert = db.get(Alert, alert_id)
        if alert is None:
            raise LookupError(f"Alert #{alert_id} not found.")
        if new_status not in {"open", "acknowledged", "resolved"}:
            raise ValueError("Invalid alert status.")
        alert.status = new_status
        db.commit()
        return {"alert_id": alert_id, "status": new_status}

    @staticmethod
    def detect_flash_sales_and_spikes(
        db: Session,
        candidate_product_ids: Optional[list[str]] = None,
        sample_limit: int = 250,
    ) -> dict[str, Any]:
        """Detect abnormal spikes in views, orders, or competitor flash drops vs baseline.

        Applies minimum historical baseline floors so small noisy fluctuations do not
        trigger false-positive flash-sale alerts.
        """
        now = utc_now()
        last_24h = now - timedelta(hours=24)
        baseline_start = now - timedelta(days=30)
        cfg = get_runtime_config()

        view_ratio_thresh = float(cfg.get("flash_sale_view_spike_ratio", 2.5))
        order_ratio_thresh = float(cfg.get("flash_sale_order_spike_ratio", 2.0))
        min_base_views = settings.flash_sale_min_baseline_views
        min_base_orders = settings.flash_sale_min_baseline_orders

        if candidate_product_ids:
            pids = candidate_product_ids
        else:
            # Focus on products with recent 24h activity for sub-second scalability across 50k items
            active_pids = db.execute(
                select(CustomerEvent.product_id)
                .where(CustomerEvent.event_timestamp >= last_24h)
                .group_by(CustomerEvent.product_id)
                .order_by(desc(func.count(CustomerEvent.event_id)))
                .limit(sample_limit)
            ).scalars().all()
            pids = list(active_pids)

        if not pids:
            return {"checked_products": 0, "spikes_detected": [], "alerts_created": 0}

        # Recent 24h views vs 30d daily baseline
        recent_views = dict(
            db.execute(
                select(CustomerEvent.product_id, func.count(CustomerEvent.event_id))
                .where(
                    CustomerEvent.product_id.in_(pids),
                    CustomerEvent.event_timestamp >= last_24h,
                    CustomerEvent.event_type.in_(["view", "Product Viewed"]),
                )
                .group_by(CustomerEvent.product_id)
            ).all()
        )
        base_views = dict(
            db.execute(
                select(CustomerEvent.product_id, func.count(CustomerEvent.event_id))
                .where(
                    CustomerEvent.product_id.in_(pids),
                    CustomerEvent.event_timestamp >= baseline_start,
                    CustomerEvent.event_timestamp < last_24h,
                    CustomerEvent.event_type.in_(["view", "Product Viewed"]),
                )
                .group_by(CustomerEvent.product_id)
            ).all()
        )

        # Recent 24h orders vs 30d daily baseline
        recent_orders = dict(
            db.execute(
                select(Sale.product_id, func.coalesce(func.sum(Sale.quantity), 0))
                .where(Sale.product_id.in_(pids), Sale.sale_date >= last_24h)
                .group_by(Sale.product_id)
            ).all()
        )
        base_orders = dict(
            db.execute(
                select(Sale.product_id, func.coalesce(func.sum(Sale.quantity), 0))
                .where(
                    Sale.product_id.in_(pids),
                    Sale.sale_date >= baseline_start,
                    Sale.sale_date < last_24h,
                )
                .group_by(Sale.product_id)
            ).all()
        )

        spikes: list[dict[str, Any]] = []
        alerts_created = 0

        for pid in pids:
            rv = int(recent_views.get(pid, 0))
            bv_total = int(base_views.get(pid, 0))
            bv_daily = max(float(min_base_views), bv_total / 29.0)
            view_ratio = rv / bv_daily

            ro = int(recent_orders.get(pid, 0))
            bo_total = int(base_orders.get(pid, 0))
            bo_daily = max(float(min_base_orders), bo_total / 29.0)
            order_ratio = ro / bo_daily

            is_view_spike = rv >= min_base_views * view_ratio_thresh and view_ratio >= view_ratio_thresh
            is_order_spike = ro >= min_base_orders * order_ratio_thresh and order_ratio >= order_ratio_thresh

            if is_view_spike or is_order_spike:
                prod = db.get(Product, pid)
                if prod is None:
                    continue
                surge = round(max(view_ratio, order_ratio), 2)
                msg = (
                    f"Demand spike on {prod.product_name}: 24h views={rv} "
                    f"(x{view_ratio:.1f} baseline), 24h orders={ro} (x{order_ratio:.1f} baseline)."
                )
                db.add(
                    Alert(
                        product_id=pid,
                        alert_type="FLASH_SALE_DEMAND_SPIKE",
                        message=msg,
                        severity="critical" if surge >= 3.5 else "high",
                        created_at=now,
                        status="open",
                    )
                )
                alerts_created += 1

                # Create temporary flash-sale pricing recommendation with expiry
                rec = PricingService.calculate_recommendation(
                    db,
                    product_id=pid,
                    flash_sale_surge_ratio=min(surge, 3.0),
                    is_flash_sale=True,
                    actor="flash_sale_detector",
                )
                spikes.append(
                    {
                        "product_id": pid,
                        "product_name": prod.product_name,
                        "recent_24h_views": rv,
                        "recent_24h_orders": ro,
                        "surge_ratio": surge,
                        "recommended_temp_price": rec["recommended_price"],
                        "expires_at": rec["expires_at"],
                    }
                )

        db.commit()
        return {
            "checked_products": len(pids),
            "spikes_detected": spikes,
            "alerts_created": alerts_created,
        }

    @staticmethod
    def simulate_demand_spike(db: Session, product_id: str, actor: str = "admin") -> dict[str, Any]:
        """Inject simulated burst of views & orders for a product and run flash sale detection."""
        prod = db.get(Product, product_id)
        if prod is None:
            raise LookupError(f"Product '{product_id}' not found.")

        now = utc_now()
        for i in range(35):
            db.add(
                CustomerEvent(
                    customer_id=f"CUST-SPIKE-{i % 10}",
                    product_id=product_id,
                    event_type="view",
                    event_timestamp=now - timedelta(minutes=i * 3),
                )
            )
        for i in range(6):
            db.add(
                Sale(
                    product_id=product_id,
                    quantity=2,
                    selling_price=float(prod.selling_price),
                    sale_date=now - timedelta(minutes=i * 10),
                    customer_id=f"CUST-SPIKE-{i}",
                )
            )
        db.commit()
        logger.info("Simulated demand spike for %s by %s", product_id, actor)
        return AlertService.detect_flash_sales_and_spikes(db, candidate_product_ids=[product_id])
