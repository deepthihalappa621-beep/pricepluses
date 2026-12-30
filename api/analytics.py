"""Analytics, demand forecasting, competitor intelligence, and reporting endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from api.auth import require_roles
from database.db import get_db
from ml.train import run_training_pipeline
from services.analytics_service import AnalyticsService
from services.competitor_service import CompetitorService

router = APIRouter(tags=["Analytics, Forecasting & Competitors"])


@router.get("/analytics/overview")
def analytics_overview(db: Session = Depends(get_db)) -> dict[str, Any]:
    """Return marketplace-wide KPIs, trends, and category breakdown."""
    return AnalyticsService.get_overview_metrics(db)


@router.get("/analytics/segments")
def analytics_segments(db: Session = Depends(get_db)) -> dict[str, Any]:
    """Return aggregate customer segmentation summary."""
    return AnalyticsService.get_customer_segmentation(db)


@router.get("/analytics/reports/{report_type}")
def export_report(
    report_type: str,
    fmt: str = Query("csv", pattern="^(csv|pdf)$"),
    db: Session = Depends(get_db),
) -> Response:
    """Export revenue, profit, inventory, performance, or price-change report as CSV or PDF."""
    df = AnalyticsService.build_report_dataframe(db, report_type=report_type)
    if fmt == "pdf":
        pdf_bytes = AnalyticsService.dataframe_to_pdf_bytes(df, title=report_type.title())
        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={"Content-Disposition": f"attachment; filename=pricepulse_{report_type}.pdf"},
        )
    return Response(
        content=df.to_csv(index=False),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename=pricepulse_{report_type}.csv"},
    )


@router.get("/forecast/{product_id}")
def get_forecast(
    product_id: str,
    horizon_days: int = Query(14, ge=1, le=60),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Return historical sales and ML multi-day demand forecast for a product."""
    try:
        return AnalyticsService.get_product_forecast(
            db, product_id=product_id, horizon_days=horizon_days
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post("/forecast/retrain")
def retrain_models(
    user: dict[str, Any] = Depends(require_roles("admin")),
) -> dict[str, Any]:
    """Retrain Random Forest and XGBoost models and reload model cache (admin required)."""
    meta = run_training_pipeline()
    return {"retrained_by": user["username"], "metadata": meta}


@router.get("/competitors/{product_id}")
def get_competitors(product_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Return competitor price comparison and market positioning for a product."""
    try:
        return CompetitorService.get_product_competitors(db, product_id=product_id)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
