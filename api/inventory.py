"""Inventory management and stockout intelligence API endpoints."""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from api.auth import require_roles
from database.db import get_db
from services.inventory_service import InventoryService
from utils.validators import ValidationError

router = APIRouter(prefix="/inventory", tags=["Inventory"])


class StockUpdateSchema(BaseModel):
    available_stock: int = Field(..., ge=0)
    reserved_stock: Optional[int] = Field(default=None, ge=0)
    warehouse_location: Optional[str] = None


@router.get("")
def get_inventory(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    filter_type: str = Query("all"),
    warehouse: Optional[str] = None,
    search: Optional[str] = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """List paginated inventory items with stockout risk and reorder metrics."""
    data = InventoryService.list_inventory(
        db=db,
        page=page,
        page_size=page_size,
        filter_type=filter_type,
        warehouse=warehouse,
        search=search,
    )
    data["summary"] = InventoryService.get_inventory_summary(db)
    return data


@router.get("/summary")
def get_inventory_summary(db: Session = Depends(get_db)) -> dict[str, Any]:
    """Retrieve aggregate inventory health statistics."""
    return InventoryService.get_inventory_summary(db)


@router.put("/{product_id}")
def update_inventory(
    product_id: str,
    body: StockUpdateSchema,
    db: Session = Depends(get_db),
    user: dict[str, Any] = Depends(require_roles("admin", "analyst")),
) -> dict[str, Any]:
    """Update stock levels for a product (admin or analyst required)."""
    try:
        return InventoryService.update_stock(
            db=db,
            product_id=product_id,
            new_available_stock=body.available_stock,
            reserved_stock=body.reserved_stock,
            warehouse_location=body.warehouse_location,
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValidationError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
