"""Dynamic pricing optimization, recommendations, and audit history API endpoints."""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from api.auth import require_roles
from database.db import get_db
from services.pricing_service import PricingService
from utils.validators import ValidationError

router = APIRouter(prefix="/pricing", tags=["Dynamic Pricing"])


class OptimizeRequest(BaseModel):
    objective: Optional[str] = Field(default=None, pattern="^(profit|revenue)$")


class ApproveRequest(BaseModel):
    recommendation_id: Optional[int] = None
    override_price: Optional[float] = Field(default=None, gt=0)


@router.get("/recommendations")
def get_recommendations(
    status_filter: Optional[str] = Query(default=None, alias="status"),
    limit: int = Query(50, ge=1, le=500),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """List recent AI pricing recommendations."""
    items = PricingService.list_recommendations(db, status=status_filter, limit=limit)
    return {"items": items, "count": len(items)}


@router.post("/optimize/{product_id}")
def optimize_price(
    product_id: str,
    body: OptimizeRequest | None = None,
    db: Session = Depends(get_db),
    user: dict[str, Any] = Depends(require_roles("admin", "analyst")),
) -> dict[str, Any]:
    """Calculate and record an optimal AI price recommendation (admin or analyst required)."""
    try:
        objective = body.objective if body else None
        return PricingService.calculate_recommendation(
            db, product_id=product_id, objective=objective, actor=user["username"]
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValidationError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc


@router.post("/approve/{product_id}")
def approve_price(
    product_id: str,
    body: ApproveRequest | None = None,
    db: Session = Depends(get_db),
    user: dict[str, Any] = Depends(require_roles("admin")),
) -> dict[str, Any]:
    """Approve a pending recommendation and apply the validated price (admin required)."""
    try:
        return PricingService.approve_recommendation(
            db,
            product_id=product_id,
            recommendation_id=body.recommendation_id if body else None,
            override_price=body.override_price if body else None,
            actor=user["username"],
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValidationError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc


@router.post("/reject/{product_id}")
def reject_price(
    product_id: str,
    recommendation_id: Optional[int] = None,
    db: Session = Depends(get_db),
    user: dict[str, Any] = Depends(require_roles("admin")),
) -> dict[str, Any]:
    """Reject a pending pricing recommendation (admin required)."""
    try:
        return PricingService.reject_recommendation(
            db, product_id=product_id, recommendation_id=recommendation_id, actor=user["username"]
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/history/{product_id}")
def get_price_history(
    product_id: str,
    limit: int = Query(50, ge=1, le=500),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Retrieve price change audit trail for a product."""
    history = PricingService.get_price_history(db, product_id=product_id, limit=limit)
    return {"product_id": product_id, "history": history}
