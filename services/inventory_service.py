"""Inventory intelligence: low-stock, overstock, stockout risk, and reorder recommendations."""

from __future__ import annotations

import math
from datetime import timedelta
from typing import Any, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from config import settings
from database.models import Alert, Inventory, Product, Sale
from utils.helpers import paginate_params, utc_now
from utils.logger import get_logger
from utils.validators import ValidationError, validate_stock_values

logger = get_logger("pricepulse.inventory")


class InventoryService:
    """Provides warehouse inventory management and risk diagnostics."""

    @staticmethod
    def get_inventory_summary(db: Session) -> dict[str, Any]:
        """Return aggregate inventory health counters across all products."""
        total_products = int(db.execute(select(func.count(Product.product_id))).scalar() or 0)
        out_of_stock = int(
            db.execute(
                select(func.count(Product.product_id)).where(Product.stock_quantity == 0)
            ).scalar()
            or 0
        )
        low_stock = int(
            db.execute(
                select(func.count(Product.product_id)).where(
                    Product.stock_quantity > 0,
                    Product.stock_quantity <= Product.reorder_level,
                )
            ).scalar()
            or 0
        )
        overstock = int(
            db.execute(
                select(func.count(Product.product_id)).where(
                    Product.stock_quantity >= Product.reorder_level * settings.overstock_multiplier
                )
            ).scalar()
            or 0
        )
        total_units = int(
            db.execute(select(func.coalesce(func.sum(Product.stock_quantity), 0))).scalar() or 0
        )
        total_inventory_value = float(
            db.execute(
                select(func.coalesce(func.sum(Product.stock_quantity * Product.cost_price), 0.0))
            ).scalar()
            or 0.0
        )
        healthy = max(0, total_products - out_of_stock - low_stock - overstock)

        return {
            "total_products": total_products,
            "total_units": total_units,
            "inventory_cost_value": round(total_inventory_value, 2),
            "out_of_stock_count": out_of_stock,
            "low_stock_count": low_stock,
            "overstock_count": overstock,
            "healthy_count": healthy,
        }

    @staticmethod
    def list_inventory(
        db: Session,
        page: int = 1,
        page_size: int = 50,
        filter_type: str = "all",
        warehouse: Optional[str] = None,
        search: Optional[str] = None,
    ) -> dict[str, Any]:
        """List paginated inventory items with stockout risk and reorder calculations."""
        safe_page, safe_size, offset = paginate_params(page, page_size)

        query = select(Product, Inventory).outerjoin(
            Inventory, Product.product_id == Inventory.product_id
        )
        count_query = select(func.count(Product.product_id)).outerjoin(
            Inventory, Product.product_id == Inventory.product_id
        )

        filters = []
        if filter_type == "low_stock":
            filters.append(Product.stock_quantity > 0)
            filters.append(Product.stock_quantity <= Product.reorder_level)
        elif filter_type == "out_of_stock":
            filters.append(Product.stock_quantity == 0)
        elif filter_type == "overstock":
            filters.append(
                Product.stock_quantity >= Product.reorder_level * settings.overstock_multiplier
            )
        elif filter_type == "at_risk":
            filters.append(Product.stock_quantity <= Product.reorder_level)

        if warehouse and warehouse != "All":
            filters.append(Inventory.warehouse_location == warehouse)
        if search:
            term = f"%{search.strip()}%"
            filters.append(
                (Product.product_id.ilike(term)) | (Product.product_name.ilike(term))
            )

        if filters:
            query = query.where(*filters)
            count_query = count_query.where(*filters)

        total = int(db.execute(count_query).scalar() or 0)
        rows = db.execute(
            query.order_by(Product.stock_quantity.asc()).offset(offset).limit(safe_size)
        ).all()

        # Fetch 30-day sales velocity in one batch query for displayed products
        pids = [prod.product_id for prod, _ in rows]
        velocity_map = InventoryService._get_sales_velocity_map(db, pids, lookback_days=30)

        items = []
        for prod, inv in rows:
            vel = velocity_map.get(prod.product_id, 0.0)
            items.append(InventoryService._build_inventory_row(prod, inv, vel))

        return {
            "items": items,
            "total": total,
            "page": safe_page,
            "page_size": safe_size,
            "total_pages": max(1, (total + safe_size - 1) // safe_size),
        }

    @staticmethod
    def _get_sales_velocity_map(
        db: Session, product_ids: list[str], lookback_days: int = 30
    ) -> dict[str, float]:
        """Compute average daily units sold over lookback_days for given product IDs."""
        if not product_ids:
            return {}
        since = utc_now() - timedelta(days=lookback_days)
        rows = db.execute(
            select(Sale.product_id, func.coalesce(func.sum(Sale.quantity), 0))
            .where(Sale.product_id.in_(product_ids), Sale.sale_date >= since)
            .group_by(Sale.product_id)
        ).all()
        return {pid: float(qty) / float(lookback_days) for pid, qty in rows}

    @staticmethod
    def _build_inventory_row(
        prod: Product, inv: Optional[Inventory], daily_velocity: float
    ) -> dict[str, Any]:
        avail = int(inv.available_stock if inv is not None else prod.stock_quantity)
        reserved = int(inv.reserved_stock if inv is not None else 0)
        warehouse = inv.warehouse_location if inv is not None else "WH-Central"

        effective_vel = max(daily_velocity, 0.05)
        days_of_cover = round(avail / effective_vel, 1) if avail > 0 else 0.0

        if avail == 0:
            risk = "Critical (Out of Stock)"
            inv_status = "out_of_stock"
        elif avail <= prod.reorder_level or days_of_cover < 3.0:
            risk = "High"
            inv_status = "low_stock"
        elif days_of_cover < settings.low_stock_days_cover:
            risk = "Medium"
            inv_status = "watch"
        elif avail >= prod.reorder_level * settings.overstock_multiplier:
            risk = "Low (Overstock)"
            inv_status = "overstock"
        else:
            risk = "Low"
            inv_status = "healthy"

        target_cover_days = 21.0
        desired_stock = math.ceil(daily_velocity * target_cover_days) + prod.reorder_level
        reorder_qty = max(0, desired_stock - avail) if avail <= prod.reorder_level * 1.5 else 0
        slow_moving = daily_velocity < 0.05 and avail > prod.reorder_level * 2

        return {
            "product_id": prod.product_id,
            "product_name": prod.product_name,
            "category": prod.category,
            "available_stock": avail,
            "reserved_stock": reserved,
            "reorder_level": int(prod.reorder_level),
            "warehouse_location": warehouse,
            "daily_velocity": round(daily_velocity, 2),
            "days_of_cover": days_of_cover,
            "stockout_risk": risk,
            "inventory_status": inv_status,
            "recommended_reorder_qty": int(reorder_qty),
            "is_slow_moving": bool(slow_moving),
            "last_updated": inv.last_updated.isoformat() if inv and inv.last_updated else None,
        }

    @staticmethod
    def update_stock(
        db: Session,
        product_id: str,
        new_available_stock: int,
        reserved_stock: Optional[int] = None,
        warehouse_location: Optional[str] = None,
    ) -> dict[str, Any]:
        """Safely update inventory stock levels and emit low-stock/stockout alerts if needed."""
        prod = db.get(Product, product_id)
        if prod is None:
            raise LookupError(f"Product '{product_id}' not found.")

        inv = db.execute(
            select(Inventory).where(Inventory.product_id == product_id)
        ).scalar_one_or_none()
        res_val = (
            int(reserved_stock)
            if reserved_stock is not None
            else (int(inv.reserved_stock) if inv is not None else 0)
        )

        validate_stock_values(int(new_available_stock), prod.reorder_level, res_val)

        now = utc_now()
        prod.stock_quantity = int(new_available_stock)
        if new_available_stock == 0:
            prod.status = "out_of_stock"
        elif prod.status == "out_of_stock":
            prod.status = "active"
        prod.updated_at = now

        if inv is None:
            inv = Inventory(
                product_id=product_id,
                available_stock=int(new_available_stock),
                reserved_stock=res_val,
                warehouse_location=warehouse_location or "WH-Central",
                last_updated=now,
            )
            db.add(inv)
        else:
            inv.available_stock = int(new_available_stock)
            inv.reserved_stock = res_val
            if warehouse_location:
                inv.warehouse_location = warehouse_location
            inv.last_updated = now

        if new_available_stock == 0:
            db.add(
                Alert(
                    product_id=product_id,
                    alert_type="OUT_OF_STOCK",
                    message=f"{prod.product_name} is now out of stock.",
                    severity="critical",
                    created_at=now,
                    status="open",
                )
            )
        elif new_available_stock <= prod.reorder_level:
            db.add(
                Alert(
                    product_id=product_id,
                    alert_type="LOW_STOCK",
                    message=(
                        f"{prod.product_name} dropped to {new_available_stock} units "
                        f"(reorder level: {prod.reorder_level})."
                    ),
                    severity="high",
                    created_at=now,
                    status="open",
                )
            )

        db.commit()
        vel_map = InventoryService._get_sales_velocity_map(db, [product_id], lookback_days=30)
        return InventoryService._build_inventory_row(prod, inv, vel_map.get(product_id, 0.0))

    @staticmethod
    def get_slow_moving_products(db: Session, limit: int = 50) -> list[dict[str, Any]]:
        """Identify products with excess stock and minimal recent sales."""
        since = utc_now() - timedelta(days=settings.slow_moving_days_threshold)
        sales_subq = (
            select(
                Sale.product_id,
                func.coalesce(func.sum(Sale.quantity), 0).label("qty_30d"),
            )
            .where(Sale.sale_date >= since)
            .group_by(Sale.product_id)
            .subquery()
        )
        rows = db.execute(
            select(
                Product,
                func.coalesce(sales_subq.c.qty_30d, 0).label("qty_30d"),
            )
            .outerjoin(sales_subq, Product.product_id == sales_subq.c.product_id)
            .where(Product.stock_quantity >= Product.reorder_level * 2)
            .order_by(func.coalesce(sales_subq.c.qty_30d, 0).asc(), Product.stock_quantity.desc())
            .limit(limit)
        ).all()

        results = []
        for prod, qty_30d in rows:
            results.append(
                {
                    "product_id": prod.product_id,
                    "product_name": prod.product_name,
                    "category": prod.category,
                    "stock_quantity": int(prod.stock_quantity),
                    "reorder_level": int(prod.reorder_level),
                    "units_sold_30d": int(qty_30d or 0),
                    "selling_price": round(float(prod.selling_price), 2),
                    "capital_tied_up": round(float(prod.stock_quantity * prod.cost_price), 2),
                }
            )
        return results
