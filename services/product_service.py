"""Product catalog CRUD, search, and paginated query service."""

from __future__ import annotations

from typing import Any, Optional

from sqlalchemy import asc, desc, func, or_, select
from sqlalchemy.orm import Session

from config import get_runtime_config
from database.models import Inventory, PriceHistory, Product
from utils.helpers import paginate_params, round_price, utc_now
from utils.logger import get_logger, get_pricing_logger
from utils.validators import (
    VALID_STATUSES,
    ValidationError,
    sanitize_text,
    validate_category,
    validate_product_pricing,
    validate_stock_values,
)

logger = get_logger("pricepulse.products")
pricing_logger = get_pricing_logger()


class ProductService:
    """Handles product CRUD, search, pagination, and catalog summaries."""

    @staticmethod
    def list_products(
        db: Session,
        page: int = 1,
        page_size: int = 50,
        search: Optional[str] = None,
        category: Optional[str] = None,
        status: Optional[str] = None,
        min_price: Optional[float] = None,
        max_price: Optional[float] = None,
        sort_by: str = "product_id",
        sort_dir: str = "asc",
    ) -> dict[str, Any]:
        """Return paginated, filtered products with total counts."""
        safe_page, safe_size, offset = paginate_params(page, page_size)

        query = select(Product)
        count_query = select(func.count(Product.product_id))

        filters = []
        if search:
            term = f"%{search.strip()}%"
            filters.append(
                or_(
                    Product.product_id.ilike(term),
                    Product.product_name.ilike(term),
                    Product.brand.ilike(term),
                )
            )
        if category and category != "All":
            filters.append(Product.category == category)
        if status and status != "All":
            filters.append(Product.status == status)
        if min_price is not None:
            filters.append(Product.selling_price >= float(min_price))
        if max_price is not None:
            filters.append(Product.selling_price <= float(max_price))

        if filters:
            query = query.where(*filters)
            count_query = count_query.where(*filters)

        sort_map = {
            "product_id": Product.product_id,
            "product_name": Product.product_name,
            "category": Product.category,
            "selling_price": Product.selling_price,
            "cost_price": Product.cost_price,
            "stock_quantity": Product.stock_quantity,
            "updated_at": Product.updated_at,
        }
        sort_col = sort_map.get(sort_by, Product.product_id)
        order_expr = desc(sort_col) if sort_dir.lower() == "desc" else asc(sort_col)

        total = int(db.execute(count_query).scalar() or 0)
        items = (
            db.execute(query.order_by(order_expr).offset(offset).limit(safe_size))
            .scalars()
            .all()
        )

        return {
            "items": [ProductService.to_dict(p) for p in items],
            "total": total,
            "page": safe_page,
            "page_size": safe_size,
            "total_pages": max(1, (total + safe_size - 1) // safe_size),
        }

    @staticmethod
    def get_product(db: Session, product_id: str) -> Optional[Product]:
        """Fetch a single Product ORM object by ID."""
        return db.get(Product, product_id)

    @staticmethod
    def create_product(db: Session, payload: dict[str, Any], actor: str = "admin") -> Product:
        """Validate and create a new product along with its inventory record."""
        pid = sanitize_text(str(payload["product_id"]), "product_id", max_length=32)
        if db.get(Product, pid) is not None:
            raise ValidationError(f"Product '{pid}' already exists.")

        name = sanitize_text(str(payload["product_name"]), "product_name", max_length=255)
        category = validate_category(str(payload["category"]))
        brand = sanitize_text(str(payload["brand"]), "brand", max_length=100)

        cost_price = round_price(payload["cost_price"])
        selling_price = round_price(payload["selling_price"])
        minimum_price = round_price(payload["minimum_price"])
        maximum_price = round_price(payload["maximum_price"])
        stock_qty = int(payload.get("stock_quantity", 0))
        reorder_level = int(payload.get("reorder_level", 10))
        status = str(payload.get("status", "active")).lower()

        if status not in VALID_STATUSES:
            raise ValidationError(f"Invalid status '{status}'. Allowed: {sorted(VALID_STATUSES)}")

        runtime_cfg = get_runtime_config()
        validate_product_pricing(
            cost_price=cost_price,
            selling_price=selling_price,
            minimum_price=minimum_price,
            maximum_price=maximum_price,
            min_profit_margin=float(runtime_cfg.get("min_profit_margin", 0.0)),
        )
        validate_stock_values(stock_qty, reorder_level)

        if stock_qty == 0:
            status = "out_of_stock"

        now = utc_now()
        product = Product(
            product_id=pid,
            product_name=name,
            category=category,
            brand=brand,
            cost_price=cost_price,
            selling_price=selling_price,
            minimum_price=minimum_price,
            maximum_price=maximum_price,
            stock_quantity=stock_qty,
            reorder_level=reorder_level,
            status=status,
            created_at=now,
            updated_at=now,
        )
        db.add(product)

        warehouse = sanitize_text(
            str(payload.get("warehouse_location", "WH-Central")),
            "warehouse_location",
            max_length=64,
        )
        inv = Inventory(
            product_id=pid,
            available_stock=stock_qty,
            reserved_stock=int(payload.get("reserved_stock", 0)),
            warehouse_location=warehouse,
            last_updated=now,
        )
        db.add(inv)
        db.commit()
        db.refresh(product)

        logger.info("Created product %s (%s) by %s", pid, name, actor)
        return product

    @staticmethod
    def update_product(
        db: Session, product_id: str, payload: dict[str, Any], actor: str = "admin"
    ) -> Product:
        """Update an existing product, validating pricing/stock invariants and auditing price edits."""
        product = db.get(Product, product_id)
        if product is None:
            raise LookupError(f"Product '{product_id}' not found.")

        old_price = float(product.selling_price)

        name = (
            sanitize_text(str(payload["product_name"]), "product_name", 255)
            if "product_name" in payload and payload["product_name"] is not None
            else product.product_name
        )
        category = (
            validate_category(str(payload["category"]))
            if "category" in payload and payload["category"] is not None
            else product.category
        )
        brand = (
            sanitize_text(str(payload["brand"]), "brand", 100)
            if "brand" in payload and payload["brand"] is not None
            else product.brand
        )
        cost_price = round_price(
            payload["cost_price"] if payload.get("cost_price") is not None else product.cost_price
        )
        selling_price = round_price(
            payload["selling_price"]
            if payload.get("selling_price") is not None
            else product.selling_price
        )
        minimum_price = round_price(
            payload["minimum_price"]
            if payload.get("minimum_price") is not None
            else product.minimum_price
        )
        maximum_price = round_price(
            payload["maximum_price"]
            if payload.get("maximum_price") is not None
            else product.maximum_price
        )
        stock_qty = int(
            payload["stock_quantity"]
            if payload.get("stock_quantity") is not None
            else product.stock_quantity
        )
        reorder_level = int(
            payload["reorder_level"]
            if payload.get("reorder_level") is not None
            else product.reorder_level
        )
        status = str(payload.get("status") or product.status).lower()
        if status not in VALID_STATUSES:
            raise ValidationError(f"Invalid status '{status}'.")

        validate_product_pricing(
            cost_price=cost_price,
            selling_price=selling_price,
            minimum_price=minimum_price,
            maximum_price=maximum_price,
            min_profit_margin=0.0,
        )
        validate_stock_values(stock_qty, reorder_level)

        if stock_qty == 0:
            status = "out_of_stock"
        elif status == "out_of_stock" and stock_qty > 0:
            status = "active"

        now = utc_now()
        product.product_name = name
        product.category = category
        product.brand = brand
        product.cost_price = cost_price
        product.selling_price = selling_price
        product.minimum_price = minimum_price
        product.maximum_price = maximum_price
        product.stock_quantity = stock_qty
        product.reorder_level = reorder_level
        product.status = status
        product.updated_at = now

        inv = db.execute(
            select(Inventory).where(Inventory.product_id == product_id)
        ).scalar_one_or_none()
        if inv is not None:
            inv.available_stock = stock_qty
            inv.last_updated = now

        if abs(selling_price - old_price) >= 0.01:
            reason = str(payload.get("change_reason") or "Manual catalog price update")
            db.add(
                PriceHistory(
                    product_id=product_id,
                    old_price=old_price,
                    new_price=selling_price,
                    change_reason=reason,
                    changed_by=actor,
                    timestamp=now,
                )
            )
            pricing_logger.info(
                "product=%s old=%.2f new=%.2f actor=%s reason=%s",
                product_id,
                old_price,
                selling_price,
                actor,
                reason,
            )

        db.commit()
        db.refresh(product)
        logger.info("Updated product %s by %s", product_id, actor)
        return product

    @staticmethod
    def delete_product(db: Session, product_id: str, actor: str = "admin") -> bool:
        """Delete a product and cascade-remove dependent records."""
        product = db.get(Product, product_id)
        if product is None:
            return False
        db.delete(product)
        db.commit()
        logger.info("Deleted product %s by %s", product_id, actor)
        return True

    @staticmethod
    def to_dict(product: Product) -> dict[str, Any]:
        """Serialize a Product ORM instance into a dictionary."""
        margin_pct = (
            ((product.selling_price - product.cost_price) / product.selling_price) * 100.0
            if product.selling_price > 0
            else 0.0
        )
        return {
            "product_id": product.product_id,
            "product_name": product.product_name,
            "category": product.category,
            "brand": product.brand,
            "cost_price": round(float(product.cost_price), 2),
            "selling_price": round(float(product.selling_price), 2),
            "minimum_price": round(float(product.minimum_price), 2),
            "maximum_price": round(float(product.maximum_price), 2),
            "stock_quantity": int(product.stock_quantity),
            "reorder_level": int(product.reorder_level),
            "status": product.status,
            "gross_margin_pct": round(margin_pct, 2),
            "created_at": product.created_at.isoformat() if product.created_at else None,
            "updated_at": product.updated_at.isoformat() if product.updated_at else None,
        }
