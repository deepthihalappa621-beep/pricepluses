"""Tests for price elasticity, dynamic pricing optimization, and guardrails."""

from __future__ import annotations

import pandas as pd
import pytest

from database.db import create_db_engine, init_db
from database.seed_data import seed_all
from ml.competitor_analysis import analyze_competitor_quotes
from ml.price_elasticity import estimate_price_elasticity
from ml.pricing_optimizer import optimize_product_price
from services.pricing_service import PricingService
from utils.validators import ValidationError


def test_minimum_margin_and_bounds_enforcement():
    """Never recommend a price below cost*(1+min_margin) or outside [min, max] & step caps."""
    product = {
        "product_id": "PRD-OPT-1",
        "selling_price": 100.0,
        "cost_price": 80.0,
        "minimum_price": 85.0,
        "maximum_price": 150.0,
        "stock_quantity": 120,
        "reorder_level": 15,
        "category": "Electronics",
        "status": "active",
    }
    res = optimize_product_price(
        product=product,
        competitor_avg_price=75.0,  # Competitor is below our cost!
        elasticity=-1.8,
        recent_daily_demands=[3.0, 4.0, 3.5],
        objective="revenue",
        min_profit_margin=0.15,  # Floor = 80 * 1.15 = 92.00
        max_increase_pct=0.20,
        max_decrease_pct=0.20,
    )
    assert res["guardrails_passed"] is True
    assert res["recommended_price"] >= 92.0
    assert res["recommended_price"] >= 85.0
    assert res["recommended_price"] <= 120.0  # Max 20% increase cap


def test_max_price_change_limit():
    """Verify recommended price stays within configured max increase/decrease percentage."""
    product = {
        "product_id": "PRD-OPT-2",
        "selling_price": 100.0,
        "cost_price": 40.0,
        "minimum_price": 50.0,
        "maximum_price": 200.0,
        "stock_quantity": 100,
        "reorder_level": 10,
        "category": "Grocery",
        "status": "active",
    }
    res = optimize_product_price(
        product=product,
        competitor_avg_price=160.0,
        elasticity=-0.4,  # Inelastic -> optimizer wants higher price
        recent_daily_demands=[5.0, 6.0, 5.5],
        objective="profit",
        min_profit_margin=0.12,
        max_increase_pct=0.10,
        max_decrease_pct=0.10,
    )
    assert res["recommended_price"] <= 110.0
    assert res["recommended_price"] >= 90.0


def test_out_of_stock_does_not_recommend_discount_or_sales():
    """Out-of-stock products must yield zero projected demand and hold price."""
    product = {
        "product_id": "PRD-OOS",
        "selling_price": 60.0,
        "cost_price": 30.0,
        "minimum_price": 40.0,
        "maximum_price": 90.0,
        "stock_quantity": 0,
        "reorder_level": 10,
        "category": "Fashion",
        "status": "out_of_stock",
    }
    res = optimize_product_price(
        product=product,
        competitor_avg_price=50.0,
        elasticity=-1.6,
        recent_daily_demands=[4.0, 5.0],
    )
    assert res["predicted_demand"] == 0.0
    assert res["expected_revenue"] == 0.0
    assert res["recommended_price"] == 60.0


def test_elasticity_sparse_data_fallback_and_valid_history():
    """Verify safe fallback on insufficient rows and negative elasticity on elastic series."""
    sparse = pd.DataFrame({"selling_price": [50.0, 50.0], "quantity": [3, 4]})
    res_sparse = estimate_price_elasticity(sparse, category="Electronics")
    assert res_sparse["confidence"] == "low"
    assert res_sparse["warning"] is not None
    assert res_sparse["elasticity"] < 0

    elastic_df = pd.DataFrame(
        {
            "selling_price": [80.0, 80.0, 90.0, 90.0, 100.0, 100.0, 110.0, 110.0, 120.0, 120.0],
            "quantity": [14, 13, 11, 10, 8, 9, 6, 7, 5, 4],
        }
    )
    res_valid = estimate_price_elasticity(elastic_df, category="Electronics")
    assert res_valid["source"] == "product_history"
    assert res_valid["elasticity"] < -0.5


def test_competitor_api_failure_fallback():
    """Missing or invalid competitor feeds must return a safe fallback without crashing."""
    empty_res = analyze_competitor_quotes(our_price=75.0, quotes_df=pd.DataFrame())
    assert empty_res["is_fallback"] is True
    assert empty_res["competitor_avg_price"] == 75.0

    bad_df = pd.DataFrame(
        {
            "competitor_name": ["CompA"],
            "competitor_price": [-10.0],
            "recorded_at": ["2026-01-01"],
        }
    )
    bad_res = analyze_competitor_quotes(our_price=75.0, quotes_df=bad_df)
    assert bad_res["is_fallback"] is True


def test_pricing_service_approval_workflow(tmp_path):
    """End-to-end PricingService recommendation -> approval -> PriceHistory audit trail."""
    db_file = tmp_path / "pricing_srv.db"
    engine = create_db_engine(f"sqlite:///{db_file.as_posix()}")
    init_db(engine)
    seed_all(n_products=20, n_sales=300, n_events=200, export_csv=False, target_engine=engine, force=True)

    from sqlalchemy.orm import sessionmaker

    Session = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    db = Session()
    try:
        rec = PricingService.calculate_recommendation(db, "PRD-000001", objective="profit")
        assert rec["status"] == "pending"
        assert rec["guardrails_passed"] is True

        approval = PricingService.approve_recommendation(
            db, "PRD-000001", recommendation_id=rec["recommendation_id"], actor="admin"
        )
        assert approval["status"] == "approved"

        history = PricingService.get_price_history(db, "PRD-000001")
        assert len(history) >= 1

        # Rejecting an invalid price below margin floor must raise ValidationError
        with pytest.raises(ValidationError):
            PricingService.approve_recommendation(
                db, "PRD-000001", override_price=0.50, actor="admin"
            )
    finally:
        db.close()
        engine.dispose()
