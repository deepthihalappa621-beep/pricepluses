"""Alerts, flash-sale monitoring, and real-time event ingestion endpoints."""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from api.auth import require_roles
from database.db import get_db
from services.alert_service import AlertService
from services.event_processor import event_processor
from utils.validators import ValidationError

router = APIRouter(tags=["Alerts & Real-Time Events"])


class AlertStatusPatch(BaseModel):
    status: str


class EventIngestSchema(BaseModel):
    event_type: str
    product_id: str
    customer_id: Optional[str] = "CUST-LIVE"
    quantity: Optional[int] = 1
    stock_quantity: Optional[int] = None
    competitor_name: Optional[str] = None
    competitor_price: Optional[float] = None
    surge_ratio: Optional[float] = None


@router.get("/alerts")
def get_alerts(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    status_filter: Optional[str] = Query(default=None, alias="status"),
    severity: Optional[str] = None,
    alert_type: Optional[str] = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """List paginated alerts for low-stock, competitor drops, and flash sales."""
    return AlertService.list_alerts(
        db=db,
        page=page,
        page_size=page_size,
        status=status_filter,
        severity=severity,
        alert_type=alert_type,
    )


@router.patch("/alerts/{alert_id}")
def update_alert(
    alert_id: int,
    body: AlertStatusPatch,
    db: Session = Depends(get_db),
    user: dict[str, Any] = Depends(require_roles("admin", "analyst")),
) -> dict[str, Any]:
    """Acknowledge or resolve an alert."""
    try:
        return AlertService.update_alert_status(db, alert_id=alert_id, new_status=body.status)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc


@router.post("/alerts/detect-flash-sales")
def detect_flash_sales(
    db: Session = Depends(get_db),
    user: dict[str, Any] = Depends(require_roles("admin", "analyst")),
) -> dict[str, Any]:
    """Scan active products for abnormal demand spikes and generate temporary recommendations."""
    return AlertService.detect_flash_sales_and_spikes(db)


@router.post("/alerts/simulate-spike/{product_id}")
def simulate_spike(
    product_id: str,
    db: Session = Depends(get_db),
    user: dict[str, Any] = Depends(require_roles("admin", "analyst")),
) -> dict[str, Any]:
    """Simulate a burst of views & orders for a product to test flash sale detection."""
    try:
        return AlertService.simulate_demand_spike(db, product_id=product_id, actor=user["username"])
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post("/events/ingest")
def ingest_event(
    body: EventIngestSchema,
    db: Session = Depends(get_db),
    user: dict[str, Any] = Depends(require_roles("admin", "analyst")),
) -> dict[str, Any]:
    """Ingest and process a real-time marketplace business event."""
    try:
        return event_processor.process_event(db, body.model_dump(exclude_none=True))
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValidationError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
