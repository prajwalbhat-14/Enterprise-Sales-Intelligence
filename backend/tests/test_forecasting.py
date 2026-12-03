import numpy as np
import pandas as pd

from app.forecasting import compare_monthly_models


def test_model_comparison_uses_chronological_holdout_and_returns_forecasts():
    months = pd.date_range("2021-01-01", periods=48, freq="MS")
    rows = []
    for region, offset in (("North", 0), ("South", 250)):
        for index, month in enumerate(months):
            seasonal = 120 * np.sin(2 * np.pi * (month.month - 1) / 12)
            rows.append({
                "order_date": month,
                "region": region,
                "revenue": 1200 + offset + index * 18 + seasonal,
            })

    result = compare_monthly_models(pd.DataFrame(rows), horizon=3)

    assert result["best_model"] in {"linear_regression", "prophet", "xgboost"}
    assert result["selection_metric"] == "RMSE"
    assert result["holdout"] == {
        "months": 6,
        "from": "2024-07",
        "to": "2024-12",
        "strategy": "chronological",
    }
    assert [model["status"] for model in result["evaluation"]] == ["ready"] * 3
    assert all(model["mae"] >= 0 and model["rmse"] >= 0 for model in result["evaluation"])
    assert all(
        model[key] is not None
        for model in result["evaluation"]
        for key in ("mape", "smape", "wape", "mase", "bias")
    )
    assert len(result["forecast"]) == 3
    assert [row["period"] for row in result["forecast"]] == ["2025-01", "2025-02", "2025-03"]
    assert all(
        np.isfinite(row[key])
        for row in result["forecast"]
        for key in ("linear_regression", "prophet", "xgboost")
    )


def test_model_comparison_reports_insufficient_history_without_fake_metrics():
    source = pd.DataFrame({
        "order_date": pd.date_range("2025-01-01", periods=8, freq="MS"),
        "region": ["North"] * 8,
        "revenue": [100, 120, 110, 125, 130, 140, 135, 150],
    })

    result = compare_monthly_models(source)

    assert result["best_model"] is None
    assert result["forecast"] == []
    assert all(model["status"] == "insufficient_history" for model in result["evaluation"])
    assert all(
        all(model[key] is None for key in ("mae", "rmse", "mape", "smape", "wape", "mase", "bias"))
        for model in result["evaluation"]
    )
