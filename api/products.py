"""Product catalog REST API endpoints."""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from api.auth import require_roles
from database.db import get_db
from services.product_service import ProductService
from utils.validators import ValidationError

router = APIRouter(prefix="/products", tags=["Products"])


class ProductCreateSchema(BaseModel):
    product_id: str = Field(..., min_length=2, max_length=32)
    product_name: str = Field(..., min_length=2, max_length=255)
    category: str = Field(..., min_length=2, max_length=64)
    brand: str = Field(..., min_length=1, max_length=100)
    cost_price: float = Field(..., gt=0)
    selling_price: float = Field(..., gt=0)
    minimum_price: float = Field(..., gt=0)
    maximum_price: float = Field(..., gt=0)
    stock_quantity: int = Field(default=0, ge=0)
    reorder_level: int = Field(default=10, ge=0)
    status: str = Field(default="active")
    warehouse_location: str = Field(default="WH-Central")


class ProductUpdateSchema(BaseModel):
    product_name: Optional[str] = Field(default=None, min_length=2, max_length=255)
    category: Optional[str] = Field(default=None, min_length=2, max_length=64)
    brand: Optional[str] = Field(default=None, min_length=1, max_length=100)
    cost_price: Optional[float] = Field(default=None, gt=0)
    selling_price: Optional[float] = Field(default=None, gt=0)
    minimum_price: Optional[float] = Field(default=None, gt=0)
    maximum_price: Optional[float] = Field(default=None, gt=0)
    stock_quantity: Optional[int] = Field(default=None, ge=0)
    reorder_level: Optional[int] = Field(default=None, ge=0)
    status: Optional[str] = None
    change_reason: Optional[str] = None


@router.get("")
def list_products(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    search: Optional[str] = None,
    category: Optional[str] = None,
    status_filter: Optional[str] = Query(default=None, alias="status"),
    min_price: Optional[float] = Query(default=None, ge=0),
    max_price: Optional[float] = Query(default=None, ge=0),
    sort_by: str = "product_id",
    sort_dir: str = "asc",
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Retrieve paginated, searchable, and filterable products."""
    return ProductService.list_products(
        db=db,
        page=page,
        page_size=page_size,
        search=search,
        category=category,
        status=status_filter,
        min_price=min_price,
        max_price=max_price,
        sort_by=sort_by,
        sort_dir=sort_dir,
    )


@router.get("/{product_id}")
def get_product(product_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Retrieve detailed information for a single product."""
    prod = ProductService.get_product(db, product_id)
    if prod is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Product '{product_id}' not found.",
        )
    return ProductService.to_dict(prod)


@router.post("", status_code=status.HTTP_201_CREATED)
def create_product(
    body: ProductCreateSchema,
    db: Session = Depends(get_db),
    user: dict[str, Any] = Depends(require_roles("admin", "analyst")),
) -> dict[str, Any]:
    """Create a new product record (admin or analyst required)."""
    try:
        prod = ProductService.create_product(db, body.model_dump(), actor=user["username"])
        return ProductService.to_dict(prod)
    except ValidationError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc


@router.put("/{product_id}")
def update_product(
    product_id: str,
    body: ProductUpdateSchema,
    db: Session = Depends(get_db),
    user: dict[str, Any] = Depends(require_roles("admin", "analyst")),
) -> dict[str, Any]:
    """Update an existing product with full validation (admin or analyst required)."""
    try:
        prod = ProductService.update_product(
            db, product_id, body.model_dump(exclude_unset=True), actor=user["username"]
        )
        return ProductService.to_dict(prod)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValidationError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc


@router.delete("/{product_id}")
def delete_product(
    product_id: str,
    db: Session = Depends(get_db),
    user: dict[str, Any] = Depends(require_roles("admin")),
) -> dict[str, Any]:
    """Delete a product from catalog (admin required)."""
    deleted = ProductService.delete_product(db, product_id, actor=user["username"])
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Product '{product_id}' not found.",
        )
    return {"deleted": True, "product_id": product_id}
