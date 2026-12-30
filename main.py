"""FastAPI application entrypoint for PricePulse backend."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from api import alerts, analytics, auth, inventory, pricing, products
from config import get_runtime_config, save_runtime_config, settings
from database.db import init_db
from ml.model_loader import load_model_bundle
from services.event_processor import event_processor
from utils.logger import get_api_error_logger, get_logger

app_logger = get_logger("pricepulse.api")
error_logger = get_api_error_logger()


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Initialize database schema, preload ML models into memory, and start event worker."""
    init_db()
    load_model_bundle()
    event_processor.start_background_worker()
    app_logger.info("PricePulse FastAPI service started.")
    yield
    event_processor.stop_background_worker()
    app_logger.info("PricePulse FastAPI service stopped.")


app = FastAPI(
    title="PricePulse Dynamic Pricing API",
    description=(
        "AI-powered dynamic pricing, demand forecasting, competitor intelligence, "
        "inventory analytics, and flash-sale detection REST API."
    ),
    version=settings.app_version,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Catch unexpected server errors cleanly without leaking internal stack traces."""
    error_logger.exception("Unhandled error on %s %s: %s", request.method, request.url.path, exc)
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"detail": "An unexpected internal error occurred. Check api_errors.log."},
    )


class SettingsUpdateSchema(BaseModel):
    min_profit_margin: float = Field(default=0.12, ge=0.0, le=0.8)
    max_price_increase_pct: float = Field(default=0.20, ge=0.01, le=1.0)
    max_price_decrease_pct: float = Field(default=0.20, ge=0.01, le=0.9)
    pricing_update_interval_minutes: int = Field(default=60, ge=1, le=1440)
    forecasting_model: str = Field(default="xgboost", pattern="^(xgboost|random_forest|best)$")
    optimization_objective: str = Field(default="profit", pattern="^(profit|revenue)$")
    auto_approve_pricing: bool = False


@app.get("/health", tags=["System"])
def health_check() -> dict[str, Any]:
    """Check API, database, and ML model readiness."""
    bundle = load_model_bundle()
    return {
        "status": "healthy",
        "app": settings.app_name,
        "version": settings.app_version,
        "ml_models_loaded": bool(bundle.get("loaded")),
    }


@app.get("/settings", tags=["Settings"])
def get_settings() -> dict[str, Any]:
    """Return active pricing and ML runtime configuration."""
    return get_runtime_config()


@app.put("/settings", tags=["Settings"])
def update_settings(
    body: SettingsUpdateSchema,
    user: dict[str, Any] = Depends(auth.require_roles("admin")),
) -> dict[str, Any]:
    """Persist administrator configuration updates (admin required)."""
    updated = save_runtime_config(body.model_dump())
    app_logger.info("Settings updated by %s: %s", user["username"], updated)
    return updated


app.include_router(auth.router)
app.include_router(products.router)
app.include_router(pricing.router)
app.include_router(inventory.router)
app.include_router(analytics.router)
app.include_router(alerts.router)
