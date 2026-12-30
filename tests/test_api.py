"""Comprehensive FastAPI backend, RBAC security, and error-handling tests."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from database.db import create_db_engine, get_db, init_db
from database.seed_data import seed_all
from main import app


@pytest.fixture()
def api_client(tmp_path):
    """Create isolated seeded database and override FastAPI get_db dependency."""
    db_file = tmp_path / "api_test.db"
    engine = create_db_engine(f"sqlite:///{db_file.as_posix()}")
    init_db(engine)
    seed_all(
        n_products=50,
        n_sales=500,
        n_events=300,
        export_csv=False,
        target_engine=engine,
        force=True,
    )
    TestingSessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)

    def _override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as client:
        yield client
    app.dependency_overrides.clear()
    engine.dispose()


def _login(client: TestClient, username: str, password: str) -> str:
    resp = client.post("/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200
    return resp.json()["access_token"]


def test_health_and_authentication_rbac(api_client: TestClient):
    """Verify health endpoint, login failures, 401 unauthenticated, and 403 RBAC checks."""
    r_health = api_client.get("/health")
    assert r_health.status_code == 200
    assert r_health.json()["status"] == "healthy"

    # Wrong password -> 401
    bad_login = api_client.post(
        "/auth/login", json={"username": "admin", "password": "wrong"}
    )
    assert bad_login.status_code == 401

    # Unauthenticated mutation -> 401
    unauth = api_client.post("/pricing/approve/PRD-000001")
    assert unauth.status_code == 401

    # Viewer cannot approve pricing or delete products -> 403
    viewer_tok = _login(api_client, "viewer", "viewer123")
    forb_approve = api_client.post(
        "/pricing/approve/PRD-000001",
        headers={"Authorization": f"Bearer {viewer_tok}"},
    )
    assert forb_approve.status_code == 403

    forb_delete = api_client.delete(
        "/products/PRD-000001",
        headers={"Authorization": f"Bearer {viewer_tok}"},
    )
    assert forb_delete.status_code == 403

    # Analyst can optimize, but cannot approve price or delete product
    analyst_tok = _login(api_client, "analyst", "analyst123")
    opt_resp = api_client.post(
        "/pricing/optimize/PRD-000001",
        json={"objective": "profit"},
        headers={"Authorization": f"Bearer {analyst_tok}"},
    )
    assert opt_resp.status_code == 200

    analyst_approve = api_client.post(
        "/pricing/approve/PRD-000001",
        headers={"Authorization": f"Bearer {analyst_tok}"},
    )
    assert analyst_approve.status_code == 403


def test_products_crud_and_validation_errors(api_client: TestClient):
    """Verify paginated listing, CRUD, 404 on missing ID, and 422 validation errors."""
    admin_tok = _login(api_client, "admin", "admin123")
    headers = {"Authorization": f"Bearer {admin_tok}"}

    list_r = api_client.get("/products?page=1&page_size=10")
    assert list_r.status_code == 200
    assert list_r.json()["total"] == 50
    assert len(list_r.json()["items"]) == 10

    missing_r = api_client.get("/products/PRD-DOES-NOT-EXIST")
    assert missing_r.status_code == 404

    invalid_r = api_client.post(
        "/products",
        json={
            "product_id": "PRD-BAD",
            "product_name": "Bad Product",
            "category": "Electronics",
            "brand": "TestBrand",
            "cost_price": 50.0,
            "selling_price": 40.0,
            "minimum_price": 60.0,
            "maximum_price": 55.0,
            "stock_quantity": 10,
        },
        headers=headers,
    )
    assert invalid_r.status_code == 422

    create_r = api_client.post(
        "/products",
        json={
            "product_id": "PRD-API-999",
            "product_name": "API Validated Keyboard",
            "category": "Electronics",
            "brand": "AeroTech",
            "cost_price": 30.0,
            "selling_price": 55.0,
            "minimum_price": 36.0,
            "maximum_price": 80.0,
            "stock_quantity": 25,
            "reorder_level": 5,
        },
        headers=headers,
    )
    assert create_r.status_code == 201

    upd_r = api_client.put(
        "/products/PRD-API-999",
        json={"selling_price": 58.0},
        headers=headers,
    )
    assert upd_r.status_code == 200
    assert upd_r.json()["selling_price"] == 58.0

    del_r = api_client.delete("/products/PRD-API-999", headers=headers)
    assert del_r.status_code == 200


def test_pricing_inventory_competitors_forecast_analytics_alerts_and_events(api_client: TestClient):
    """Exercise all core REST endpoints end-to-end."""
    admin_tok = _login(api_client, "admin", "admin123")
    headers = {"Authorization": f"Bearer {admin_tok}"}

    # Optimize & Approve
    opt = api_client.post("/pricing/optimize/PRD-000002", headers=headers)
    assert opt.status_code == 200
    rec_id = opt.json()["recommendation_id"]

    recs = api_client.get("/pricing/recommendations")
    assert recs.status_code == 200
    assert recs.json()["count"] >= 1

    appr = api_client.post(
        "/pricing/approve/PRD-000002",
        json={"recommendation_id": rec_id},
        headers=headers,
    )
    assert appr.status_code == 200

    hist = api_client.get("/pricing/history/PRD-000002")
    assert hist.status_code == 200
    assert len(hist.json()["history"]) >= 1

    # Inventory, Competitors, Forecast, Analytics, Reports
    assert api_client.get("/inventory").status_code == 200
    assert api_client.get("/competitors/PRD-000002").status_code == 200
    assert api_client.get("/forecast/PRD-000002").status_code == 200
    assert api_client.get("/analytics/overview").status_code == 200
    assert api_client.get("/alerts").status_code == 200

    csv_rep = api_client.get("/analytics/reports/revenue?fmt=csv")
    assert csv_rep.status_code == 200
    assert "text/csv" in csv_rep.headers["content-type"]

    pdf_rep = api_client.get("/analytics/reports/profit?fmt=pdf")
    assert pdf_rep.status_code == 200
    assert "application/pdf" in pdf_rep.headers["content-type"]

    # Real-time event ingestion & invalid event rejection
    ev_ok = api_client.post(
        "/events/ingest",
        json={
            "event_type": "Competitor Price Changed",
            "product_id": "PRD-000002",
            "competitor_name": "MegaRetail",
            "competitor_price": 12.0,
        },
        headers=headers,
    )
    assert ev_ok.status_code == 200

    ev_bad = api_client.post(
        "/events/ingest",
        json={"event_type": "UnknownEvent", "product_id": "PRD-000002"},
        headers=headers,
    )
    assert ev_bad.status_code == 422
