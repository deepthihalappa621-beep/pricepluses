"""Central configuration management for PricePulse."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
MODELS_DIR = BASE_DIR / "models"
LOGS_DIR = BASE_DIR / "logs"
DATABASE_DIR = BASE_DIR / "database"
RUNTIME_SETTINGS_PATH = LOGS_DIR / "runtime_settings.json"


class Settings(BaseSettings):
    """Application settings loaded from environment variables with safe defaults."""

    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "PricePulse"
    app_version: str = "1.0.0"
    environment: str = "local"

    # Database: SQLite by default, compatible with PostgreSQL via DATABASE_URL
    database_url: str = Field(
        default=f"sqlite:///{(DATABASE_DIR / 'pricepulse.db').as_posix()}"
    )

    # Security & Authentication
    jwt_secret_key: str = Field(
        default="pricepulse-local-dev-secret-change-in-production-2026"
    )
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 480

    # Pricing & Guardrails
    min_profit_margin: float = 0.12          # 12% minimum gross margin over cost
    max_price_increase_pct: float = 0.20     # 20% max single-step increase
    max_price_decrease_pct: float = 0.20     # 20% max single-step decrease
    pricing_update_interval_minutes: int = 60
    default_optimization_objective: str = "profit"  # "profit" or "revenue"
    default_forecast_model: str = "xgboost"         # "xgboost" or "random_forest"
    auto_approve_pricing: bool = False              # Approval mode by default

    # Flash Sale & Anomaly Detection Thresholds
    flash_sale_view_spike_ratio: float = 2.5
    flash_sale_order_spike_ratio: float = 2.0
    flash_sale_min_baseline_views: int = 10
    flash_sale_min_baseline_orders: int = 2
    competitor_drop_alert_pct: float = 0.15
    flash_sale_expiry_hours: int = 6

    # Inventory Thresholds
    overstock_multiplier: float = 4.0
    low_stock_days_cover: float = 7.0
    slow_moving_days_threshold: int = 30

    # Seeding & Performance
    random_seed: int = 42
    seed_product_count: int = 50000
    api_base_url: str = "http://127.0.0.1:8000"


settings = Settings()

# Ensure required runtime directories exist
DATA_DIR.mkdir(parents=True, exist_ok=True)
MODELS_DIR.mkdir(parents=True, exist_ok=True)
LOGS_DIR.mkdir(parents=True, exist_ok=True)


DEFAULT_RUNTIME_CONFIG: dict[str, Any] = {
    "min_profit_margin": settings.min_profit_margin,
    "max_price_increase_pct": settings.max_price_increase_pct,
    "max_price_decrease_pct": settings.max_price_decrease_pct,
    "pricing_update_interval_minutes": settings.pricing_update_interval_minutes,
    "forecasting_model": settings.default_forecast_model,
    "optimization_objective": settings.default_optimization_objective,
    "auto_approve_pricing": settings.auto_approve_pricing,
    "flash_sale_view_spike_ratio": settings.flash_sale_view_spike_ratio,
    "flash_sale_order_spike_ratio": settings.flash_sale_order_spike_ratio,
    "competitor_drop_alert_pct": settings.competitor_drop_alert_pct,
}


def get_runtime_config() -> dict[str, Any]:
    """Load persisted administrator runtime configuration merged with defaults."""
    config = dict(DEFAULT_RUNTIME_CONFIG)
    if RUNTIME_SETTINGS_PATH.exists():
        try:
            with open(RUNTIME_SETTINGS_PATH, "r", encoding="utf-8") as fp:
                saved = json.load(fp)
            if isinstance(saved, dict):
                config.update(saved)
        except (OSError, json.JSONDecodeError):
            pass
    return config


def save_runtime_config(updates: dict[str, Any]) -> dict[str, Any]:
    """Validate and persist runtime configuration updates."""
    current = get_runtime_config()
    current.update(updates)
    RUNTIME_SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(RUNTIME_SETTINGS_PATH, "w", encoding="utf-8") as fp:
        json.dump(current, fp, indent=2)
    return current
