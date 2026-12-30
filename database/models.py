"""SQLAlchemy ORM models for PricePulse (SQLite and PostgreSQL compatible)."""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from utils.helpers import utc_now


class Base(DeclarativeBase):
    """Base declarative class for all ORM models."""


class Product(Base):
    """Core marketplace product catalog table."""

    __tablename__ = "products"
    __table_args__ = (
        CheckConstraint("cost_price > 0", name="ck_products_cost_pos"),
        CheckConstraint("selling_price > 0", name="ck_products_price_pos"),
        CheckConstraint("minimum_price > 0", name="ck_products_min_pos"),
        CheckConstraint("maximum_price >= minimum_price", name="ck_products_max_ge_min"),
        CheckConstraint("stock_quantity >= 0", name="ck_products_stock_nonneg"),
        CheckConstraint("reorder_level >= 0", name="ck_products_reorder_nonneg"),
        Index("idx_products_category", "category"),
        Index("idx_products_name", "product_name"),
        Index("idx_products_status", "status"),
        Index("idx_products_stock", "stock_quantity", "reorder_level"),
    )

    product_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    product_name: Mapped[str] = mapped_column(String(255), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    brand: Mapped[str] = mapped_column(String(100), nullable=False)
    cost_price: Mapped[float] = mapped_column(Float, nullable=False)
    selling_price: Mapped[float] = mapped_column(Float, nullable=False)
    minimum_price: Mapped[float] = mapped_column(Float, nullable=False)
    maximum_price: Mapped[float] = mapped_column(Float, nullable=False)
    stock_quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    reorder_level: Mapped[int] = mapped_column(Integer, nullable=False, default=10)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utc_now, onupdate=utc_now
    )

    sales: Mapped[list["Sale"]] = relationship(
        back_populates="product", cascade="all, delete-orphan"
    )
    inventory: Mapped[Optional["Inventory"]] = relationship(
        back_populates="product", uselist=False, cascade="all, delete-orphan"
    )
    competitor_prices: Mapped[list["CompetitorPrice"]] = relationship(
        back_populates="product", cascade="all, delete-orphan"
    )
    customer_events: Mapped[list["CustomerEvent"]] = relationship(
        back_populates="product", cascade="all, delete-orphan"
    )
    price_history: Mapped[list["PriceHistory"]] = relationship(
        back_populates="product", cascade="all, delete-orphan"
    )
    forecasts: Mapped[list["Forecast"]] = relationship(
        back_populates="product", cascade="all, delete-orphan"
    )
    alerts: Mapped[list["Alert"]] = relationship(
        back_populates="product", cascade="all, delete-orphan"
    )
    recommendations: Mapped[list["PricingRecommendation"]] = relationship(
        back_populates="product", cascade="all, delete-orphan"
    )


class Sale(Base):
    """Historical and real-time order line items."""

    __tablename__ = "sales"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_sales_qty_pos"),
        CheckConstraint("selling_price > 0", name="ck_sales_price_pos"),
        Index("idx_sales_product_date", "product_id", "sale_date"),
        Index("idx_sales_customer", "customer_id"),
        Index("idx_sales_date", "sale_date"),
    )

    sale_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    product_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("products.product_id", ondelete="CASCADE"), nullable=False
    )
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    selling_price: Mapped[float] = mapped_column(Float, nullable=False)
    sale_date: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    customer_id: Mapped[str] = mapped_column(String(32), nullable=False)

    product: Mapped["Product"] = relationship(back_populates="sales")


class Inventory(Base):
    """Warehouse inventory records per product."""

    __tablename__ = "inventory"
    __table_args__ = (
        CheckConstraint("available_stock >= 0", name="ck_inv_avail_nonneg"),
        CheckConstraint("reserved_stock >= 0", name="ck_inv_res_nonneg"),
        Index("idx_inventory_warehouse", "warehouse_location"),
    )

    inventory_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    product_id: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("products.product_id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    available_stock: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    reserved_stock: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    warehouse_location: Mapped[str] = mapped_column(String(64), nullable=False)
    last_updated: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)

    product: Mapped["Product"] = relationship(back_populates="inventory")


class CompetitorPrice(Base):
    """Observed competitor price snapshots."""

    __tablename__ = "competitor_prices"
    __table_args__ = (
        CheckConstraint("competitor_price > 0", name="ck_comp_price_pos"),
        Index("idx_comp_product_time", "product_id", "recorded_at"),
    )

    competitor_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    product_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("products.product_id", ondelete="CASCADE"), nullable=False
    )
    competitor_name: Mapped[str] = mapped_column(String(64), nullable=False)
    competitor_price: Mapped[float] = mapped_column(Float, nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)

    product: Mapped["Product"] = relationship(back_populates="competitor_prices")


class CustomerEvent(Base):
    """Customer clickstream and marketplace activity events."""

    __tablename__ = "customer_events"
    __table_args__ = (
        Index("idx_events_product_type_time", "product_id", "event_type", "event_timestamp"),
        Index("idx_events_customer", "customer_id"),
    )

    event_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    customer_id: Mapped[str] = mapped_column(String(32), nullable=False)
    product_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("products.product_id", ondelete="CASCADE"), nullable=False
    )
    event_type: Mapped[str] = mapped_column(String(48), nullable=False)
    event_timestamp: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)

    product: Mapped["Product"] = relationship(back_populates="customer_events")


class PriceHistory(Base):
    """Audit trail of all product price changes."""

    __tablename__ = "price_history"
    __table_args__ = (
        CheckConstraint("old_price > 0", name="ck_ph_old_pos"),
        CheckConstraint("new_price > 0", name="ck_ph_new_pos"),
        Index("idx_price_history_product_time", "product_id", "timestamp"),
    )

    history_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    product_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("products.product_id", ondelete="CASCADE"), nullable=False
    )
    old_price: Mapped[float] = mapped_column(Float, nullable=False)
    new_price: Mapped[float] = mapped_column(Float, nullable=False)
    change_reason: Mapped[str] = mapped_column(Text, nullable=False)
    changed_by: Mapped[str] = mapped_column(String(64), nullable=False, default="system")
    timestamp: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)

    product: Mapped["Product"] = relationship(back_populates="price_history")


class Forecast(Base):
    """Stored demand forecasts generated by ML models."""

    __tablename__ = "forecasts"
    __table_args__ = (
        CheckConstraint("predicted_demand >= 0", name="ck_forecast_nonneg"),
        Index("idx_forecasts_product_date", "product_id", "forecast_date"),
    )

    forecast_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    product_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("products.product_id", ondelete="CASCADE"), nullable=False
    )
    predicted_demand: Mapped[float] = mapped_column(Float, nullable=False)
    forecast_date: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    model_version: Mapped[str] = mapped_column(String(64), nullable=False)
    confidence_lower: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    confidence_upper: Mapped[Optional[float]] = mapped_column(Float, nullable=True)

    product: Mapped["Product"] = relationship(back_populates="forecasts")


class Alert(Base):
    """Inventory, competitor, and flash sale operational alerts."""

    __tablename__ = "alerts"
    __table_args__ = (Index("idx_alerts_status_severity", "status", "severity", "created_at"),)

    alert_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    product_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("products.product_id", ondelete="CASCADE"), nullable=False
    )
    alert_type: Mapped[str] = mapped_column(String(64), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="open")

    product: Mapped["Product"] = relationship(back_populates="alerts")


class User(Base):
    """Application user accounts with hashed passwords and RBAC roles."""

    __tablename__ = "users"

    user_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False, default="viewer")


class PricingRecommendation(Base):
    """Persisted AI pricing recommendations with approval workflow & expiry support."""

    __tablename__ = "pricing_recommendations"
    __table_args__ = (
        CheckConstraint("current_price > 0", name="ck_rec_curr_pos"),
        CheckConstraint("recommended_price > 0", name="ck_rec_prop_pos"),
        CheckConstraint("predicted_demand >= 0", name="ck_rec_dem_nonneg"),
        Index("idx_recommendations_product_status", "product_id", "status"),
    )

    recommendation_id: Mapped[int] = mapped_column(
        Integer, primary_key=True, autoincrement=True
    )
    product_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("products.product_id", ondelete="CASCADE"), nullable=False
    )
    current_price: Mapped[float] = mapped_column(Float, nullable=False)
    recommended_price: Mapped[float] = mapped_column(Float, nullable=False)
    competitor_avg_price: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    predicted_demand: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    expected_revenue: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    expected_profit: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    price_elasticity: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    objective: Mapped[str] = mapped_column(String(32), nullable=False, default="profit")
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="pending")
    is_flash_sale: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)
    reviewed_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)

    product: Mapped["Product"] = relationship(back_populates="recommendations")
