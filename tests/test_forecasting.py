"""Tests for demand forecasting, chronological split, missing data handling, and Joblib persistence."""

from __future__ import annotations

import pandas as pd
import pytest

from database.db import create_db_engine, init_db
from database.seed_data import seed_all
from ml.data_preprocessing import clean_demand_dataframe, load_daily_demand_dataset
from ml.demand_forecasting import predict_demand_horizon, train_and_compare_models
from ml.model_loader import get_model_for_preference
from ml.train import run_training_pipeline


@pytest.fixture()
def seeded_ml_env(tmp_path):
    db_file = tmp_path / "ml_test.db"
    models_dir = tmp_path / "models"
    engine = create_db_engine(f"sqlite:///{db_file.as_posix()}")
    init_db(engine)
    seed_all(
        n_products=60,
        n_sales=1500,
        n_events=400,
        export_csv=False,
        target_engine=engine,
        force=True,
    )
    try:
        yield engine, models_dir
    finally:
        engine.dispose()


def test_missing_data_handling_in_cleaning():
    """Verify cleaning removes invalid prices/dates and fills missing competitor values."""
    raw = pd.DataFrame(
        {
            "product_id": ["P1", "P1", "P2", "P3"],
            "sale_day": ["2026-01-01", "bad-date", "2026-01-02", "2026-01-03"],
            "demand_qty": [3, 2, -1, 5],
            "selling_price": [25.0, 25.0, 10.0, 40.0],
            "cost_price": [None, 12.0, 5.0, 20.0],
            "stock_quantity": [-4, 10, 10, None],
            "category": [None, "Electronics", "Books", "Electronics"],
            "competitor_avg_price": [None, 24.0, 11.0, None],
            "competitor_min_price": [None, 22.0, 10.0, None],
        }
    )
    cleaned = clean_demand_dataframe(raw)
    assert len(cleaned) == 2
    assert (cleaned["stock_quantity"] >= 0).all()
    assert cleaned["competitor_avg_price"].notna().all()
    assert cleaned["cost_price"].notna().all()


def test_train_compare_and_persist_models(seeded_ml_env):
    """Verify RF vs XGBoost training, chronological evaluation, and Joblib loading."""
    engine, models_dir = seeded_ml_env
    meta = run_training_pipeline(target_engine=engine, models_dir=models_dir, max_rows=5000)

    assert meta["best_model_name"] in {"random_forest", "xgboost"}
    assert "random_forest" in meta["metrics"]
    assert "xgboost" in meta["metrics"]
    for m in meta["metrics"].values():
        assert m["mae"] >= 0
        assert m["rmse"] >= 0

    model, encoder, info = get_model_for_preference("best", models_dir=models_dir)
    assert model is not None
    assert encoder is not None
    assert info["model_name"] == meta["best_model_name"]

    preds = predict_demand_horizon(
        model=model,
        encoder=encoder,
        selling_price=50.0,
        competitor_avg_price=52.0,
        stock_quantity=80,
        category="Electronics",
        recent_daily_demands=[2.0, 3.0, 4.0],
        horizon_days=7,
    )
    assert len(preds) == 7
    assert all(p["predicted_demand"] >= 0 for p in preds)
    assert all(p["confidence_upper"] >= p["confidence_lower"] for p in preds)


def test_insufficient_data_raises_clean_error():
    """Verify insufficient rows produce a clear ValueError rather than silent failure."""
    tiny_df = pd.DataFrame(
        {
            "product_id": ["P1", "P1"],
            "sale_day": pd.to_datetime(["2026-01-01", "2026-01-02"]),
            "demand_qty": [2.0, 3.0],
            "selling_price": [20.0, 21.0],
            "cost_price": [10.0, 10.0],
            "stock_quantity": [15, 12],
            "category": ["Books", "Books"],
            "competitor_avg_price": [21.0, 21.0],
            "competitor_min_price": [20.0, 20.0],
        }
    )
    with pytest.raises(ValueError, match="Insufficient observations"):
        train_and_compare_models(tiny_df)
