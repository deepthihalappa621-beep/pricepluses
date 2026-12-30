"""Tests for database schema, product CRUD, and inventory intelligence."""

from __future__ import annotations

import pytest
from sqlalchemy import text

from database.db import create_db_engine, init_db
from database.seed_data import seed_all
from services.inventory_service import InventoryService
from services.product_service import ProductService
from utils.validators import ValidationError


@pytest.fixture()
def temp_db_session(tmp_path):
    """Create an isolated seeded SQLite database for testing."""
    db_file = tmp_path / "test_pricepulse.db"
    engine = create_db_engine(f"sqlite:///{db_file.as_posix()}")
    init_db(engine)
    seed_all(
        n_products=120,
        n_sales=800,
        n_events=600,
        export_csv=False,
        target_engine=engine,
        force=True,
    )
    from sqlalchemy.orm import sessionmaker

    Session = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    session = Session()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def test_seeded_constraints_and_counts(temp_db_session):
    """Verify no negative stock, non-positive cost, or invalid bounds exist."""
    bad_costs = temp_db_session.execute(
        text("SELECT COUNT(*) FROM products WHERE cost_price <= 0")
    ).scalar()
    neg_stock = temp_db_session.execute(
        text("SELECT COUNT(*) FROM products WHERE stock_quantity < 0")
    ).scalar()
    bad_bounds = temp_db_session.execute(
        text("SELECT COUNT(*) FROM products WHERE minimum_price > maximum_price")
    ).scalar()
    total = temp_db_session.execute(text("SELECT COUNT(*) FROM products")).scalar()

    assert total == 120
    assert bad_costs == 0
    assert neg_stock == 0
    assert bad_bounds == 0


def test_product_crud_lifecycle(temp_db_session):
    """Test creating, listing, updating, and deleting a product."""
    created = ProductService.create_product(
        temp_db_session,
        {
            "product_id": "PRD-TEST-001",
            "product_name": "Test Wireless Mouse",
            "category": "Electronics",
            "brand": "AeroTech",
            "cost_price": 20.0,
            "selling_price": 35.0,
            "minimum_price": 24.0,
            "maximum_price": 50.0,
            "stock_quantity": 40,
            "reorder_level": 10,
        },
    )
    assert created.product_id == "PRD-TEST-001"

    listing = ProductService.list_products(temp_db_session, search="PRD-TEST-001")
    assert listing["total"] == 1
    assert listing["items"][0]["selling_price"] == 35.0

    updated = ProductService.update_product(
        temp_db_session,
        "PRD-TEST-001",
        {"selling_price": 38.0, "change_reason": "Unit test price edit"},
    )
    assert updated.selling_price == 38.0

    hist_count = temp_db_session.execute(
        text("SELECT COUNT(*) FROM price_history WHERE product_id = 'PRD-TEST-001'")
    ).scalar()
    assert hist_count == 1

    assert ProductService.delete_product(temp_db_session, "PRD-TEST-001") is True
    assert ProductService.get_product(temp_db_session, "PRD-TEST-001") is None


def test_inventory_validation_and_alerts(temp_db_session):
    """Reject negative stock and verify low-stock / out-of-stock alert emission."""
    with pytest.raises(ValidationError):
        InventoryService.update_stock(temp_db_session, "PRD-000001", -5)

    row = InventoryService.update_stock(temp_db_session, "PRD-000001", 0)
    assert row["available_stock"] == 0
    assert row["inventory_status"] == "out_of_stock"

    alert_count = temp_db_session.execute(
        text(
            "SELECT COUNT(*) FROM alerts WHERE product_id = 'PRD-000001' "
            "AND alert_type = 'OUT_OF_STOCK'"
        )
    ).scalar()
    assert alert_count >= 1


def test_inventory_summary_and_pagination(temp_db_session):
    """Verify inventory summary counters and pagination work cleanly."""
    summary = InventoryService.get_inventory_summary(temp_db_session)
    assert summary["total_products"] == 120
    assert summary["total_units"] >= 0

    page1 = InventoryService.list_inventory(temp_db_session, page=1, page_size=20)
    assert len(page1["items"]) == 20
    assert page1["total"] == 120
