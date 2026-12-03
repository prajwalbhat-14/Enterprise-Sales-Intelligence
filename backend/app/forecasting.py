"""Monthly model comparison with a chronological holdout."""
import math

import numpy as np
import pandas as pd
import xgboost as xgb
from prophet import Prophet


_MODEL_LABELS = {
    "linear_regression": "Linear Regression",
    "prophet": "Prophet",
    "xgboost": "XGBoost",
}
_BASE_FEATURES = ["lag_1", "lag_3", "lag_6", "rolling_mean_3", "rolling_mean_6", "month", "quarter"]


def _monthly_panel(source: pd.DataFrame) -> tuple[pd.DataFrame, list[str], pd.DatetimeIndex]:
    frame = source[["order_date", "region", "revenue"]].copy()
    frame["region"] = frame["region"].fillna("Unknown").astype(str)
    monthly = (
        frame.groupby(["region", pd.Grouper(key="order_date", freq="MS")], observed=True)
        .revenue.sum()
        .rename("y")
    )
    if monthly.empty:
        return pd.DataFrame(columns=["region", "ds", "y"]), [], pd.DatetimeIndex([])

    regions = sorted(monthly.index.get_level_values("region").unique().tolist())
    months = pd.date_range(
        monthly.index.get_level_values("order_date").min(),
        monthly.index.get_level_values("order_date").max(),
        freq="MS",
    )
    index = pd.MultiIndex.from_product([regions, months], names=["region", "ds"])
    panel = monthly.rename_axis(index=["region", "ds"]).reindex(index, fill_value=0).reset_index()
    return panel, regions, months


def _features(panel: pd.DataFrame, regions: list[str]) -> tuple[np.ndarray, list[str]]:
    grouped = panel.groupby("region", sort=False)["y"]
    base = pd.DataFrame(index=panel.index)
    base["lag_1"] = grouped.shift(1)
    base["lag_3"] = grouped.shift(3)
    base["lag_6"] = grouped.shift(6)
    base["rolling_mean_3"] = grouped.transform(lambda values: values.shift(1).rolling(3, min_periods=3).mean())
    base["rolling_mean_6"] = grouped.transform(lambda values: values.shift(1).rolling(6, min_periods=6).mean())
    base["month"] = panel["ds"].dt.month.astype(float)
    base["quarter"] = panel["ds"].dt.quarter.astype(float)

    region_codes = {name: index for index, name in enumerate(regions)}
    codes = panel["region"].map(region_codes).to_numpy(dtype=int)
    region_features = np.zeros((len(panel), len(regions)), dtype=float)
    region_features[np.arange(len(panel)), codes] = 1.0
    names = _BASE_FEATURES + [f"region_{index}" for index in range(len(regions))]
    return np.column_stack([base.to_numpy(dtype=float), region_features]), names


def _linear_forecast(values: np.ndarray, periods: int) -> np.ndarray:
    time = np.arange(len(values), dtype=float)
    design = np.column_stack([np.ones(len(values)), time])
    coefficients, _, _, _ = np.linalg.lstsq(design, values, rcond=None)
    future = np.arange(len(values), len(values) + periods, dtype=float)
    return np.column_stack([np.ones(periods), future]) @ coefficients


def _prophet_forecast(train: pd.DataFrame, future_dates: pd.DatetimeIndex) -> np.ndarray:
    model = Prophet(
        yearly_seasonality=len(train) >= 24,
        weekly_seasonality=False,
        daily_seasonality=False,
        uncertainty_samples=0,
    )
    model.fit(train[["ds", "y"]])
    future = pd.DataFrame({"ds": future_dates})
    return model.predict(future)["yhat"].to_numpy(dtype=float)


def _xgb_model(panel: pd.DataFrame, regions: list[str], cutoff: pd.Timestamp) -> tuple[xgb.Booster, list[str]]:
    matrix, feature_names = _features(panel, regions)
    valid_features = np.isfinite(matrix).all(axis=1)
    training = (panel["ds"] < cutoff).to_numpy() & valid_features
    if int(training.sum()) < 8:
        raise ValueError("Not enough lagged monthly rows to train XGBoost; at least eight are required.")

    dataset = xgb.DMatrix(
        matrix[training],
        label=panel.loc[training, "y"].to_numpy(dtype=float),
        feature_names=feature_names,
    )
    model = xgb.train(
        {
            "objective": "reg:squarederror",
            "max_depth": 3,
            "eta": 0.04,
            "subsample": 0.9,
            "colsample_bytree": 0.9,
            "tree_method": "hist",
            "seed": 42,
            "nthread": 1,
        },
        dataset,
        num_boost_round=160,
        verbose_eval=False,
    )
    return model, feature_names


def _xgb_recursive_forecast(
    model: xgb.Booster,
    panel: pd.DataFrame,
    regions: list[str],
    feature_names: list[str],
    forecast_dates: pd.DatetimeIndex,
) -> np.ndarray:
    histories: dict[str, list[float]] = {}
    for region in regions:
        history = panel.loc[panel["region"].eq(region), "y"]
        histories[region] = [float(value) for value in history]
    results = []
    for date in forecast_dates:
        rows = []
        for index, region in enumerate(regions):
            values = histories[region]
            row = [
                values[-1],
                values[-3],
                values[-6],
                float(np.mean(values[-3:])),
                float(np.mean(values[-6:])),
                float(date.month),
                float(date.quarter),
            ]
            row.extend(1.0 if position == index else 0.0 for position in range(len(regions)))
            rows.append(row)

        matrix = np.asarray(rows, dtype=float)
        predictions = model.predict(xgb.DMatrix(matrix, feature_names=feature_names))
        for region, prediction in zip(regions, predictions):
            histories[region].append(float(prediction))
        results.append(float(np.sum(predictions)))
    return np.asarray(results, dtype=float)


def _metrics(actual: np.ndarray, predicted: np.ndarray, training: np.ndarray) -> dict:
    errors = predicted - actual
    nonzero = np.abs(actual) > 0
    mape = float(np.mean(np.abs(errors[nonzero] / actual[nonzero])) * 100) if nonzero.any() else None
    symmetric_denominator = np.abs(actual) + np.abs(predicted)
    symmetric_errors = np.divide(
        2 * np.abs(errors),
        symmetric_denominator,
        out=np.zeros_like(errors, dtype=float),
        where=symmetric_denominator > 0,
    )
    actual_total = float(np.sum(np.abs(actual)))
    naive_lag = 12 if len(training) > 12 else 1
    naive_errors = np.abs(training[naive_lag:] - training[:-naive_lag])
    naive_scale = float(np.mean(naive_errors)) if len(naive_errors) else 0.0
    mae = float(np.mean(np.abs(errors)))
    wape = float(np.sum(np.abs(errors)) / actual_total * 100) if actual_total > 0 else None
    return {
        "mae": round(mae, 2),
        "rmse": round(float(math.sqrt(np.mean(np.square(errors)))), 2),
        "mape": round(mape, 2) if mape is not None else None,
        "smape": round(float(np.mean(symmetric_errors)) * 100, 2),
        "wape": round(wape, 2) if wape is not None else None,
        "mase": round(mae / naive_scale, 4) if naive_scale > 0 else None,
        "bias": round(float(np.mean(errors)), 2),
    }


def compare_monthly_models(source: pd.DataFrame, horizon: int = 6) -> dict:
    """Compare all models on the latest chronological holdout and forecast monthly revenue."""
    horizon = max(1, min(int(horizon), 18))
    panel, regions, months = _monthly_panel(source)
    if len(months) < 18:
        return {
            "frequency": "month",
            "best_model": None,
            "selection_metric": "RMSE",
            "holdout": {"months": 0, "from": None, "to": None, "strategy": "chronological"},
            "evaluation": [{
                "key": key,
                "model": label,
                "status": "insufficient_history",
                "reason": "At least 18 monthly periods are required for a seasonal chronological holdout.",
                "mae": None,
                "rmse": None,
                "mape": None,
                "smape": None,
                "wape": None,
                "mase": None,
                "bias": None,
            } for key, label in _MODEL_LABELS.items()],
            "forecast": [],
        }

    holdout_count = min(6, max(3, math.ceil(len(months) * 0.2)))
    cutoff_index = len(months) - holdout_count
    cutoff = pd.Timestamp(months[cutoff_index])
    holdout_dates = months[cutoff_index:]
    train_dates = months[:cutoff_index]
    total_series = panel.groupby("ds", sort=True)["y"].sum().reindex(months, fill_value=0)
    train_series = total_series.iloc[:cutoff_index]
    actual = total_series.iloc[cutoff_index:].to_numpy(dtype=float)

    linear_test = _linear_forecast(train_series.to_numpy(dtype=float), holdout_count)
    prophet_test = _prophet_forecast(
        pd.DataFrame({"ds": train_dates, "y": train_series.to_numpy(dtype=float)}),
        holdout_dates,
    )

    xgb_model, feature_names = _xgb_model(panel, regions, cutoff)
    xgb_history: pd.DataFrame = panel.loc[
        panel["ds"] < cutoff,
        ["region", "ds", "y"],
    ].copy()
    xgb_test = _xgb_recursive_forecast(
        xgb_model,
        xgb_history,
        regions,
        feature_names,
        holdout_dates,
    )

    evaluation = []
    for key, label, predictions in (
        ("linear_regression", _MODEL_LABELS["linear_regression"], linear_test),
        ("prophet", _MODEL_LABELS["prophet"], prophet_test),
        ("xgboost", _MODEL_LABELS["xgboost"], xgb_test),
    ):
        evaluation.append({
            "key": key,
            "model": label,
            "status": "ready",
            **_metrics(actual, predictions, train_series.to_numpy(dtype=float)),
        })

    best_model = min(evaluation, key=lambda result: result["rmse"])["key"]
    next_month = pd.Timestamp(months[-1]) + pd.offsets.MonthBegin(1)
    future_dates = pd.date_range(next_month, periods=horizon, freq="MS")
    linear_future = _linear_forecast(total_series.to_numpy(dtype=float), horizon)
    prophet_future = _prophet_forecast(
        pd.DataFrame({"ds": months, "y": total_series.to_numpy(dtype=float)}),
        future_dates,
    )
    fitted_xgb, future_feature_names = _xgb_model(panel, regions, pd.Timestamp(next_month))
    xgb_future = _xgb_recursive_forecast(
        fitted_xgb,
        panel,
        regions,
        future_feature_names,
        future_dates,
    )
    forecast_values = {
        "linear_regression": linear_future,
        "prophet": prophet_future,
        "xgboost": xgb_future,
    }
    forecast = [{
        "period": date.strftime("%Y-%m"),
        **{
            key: round(float(values[index]), 2)
            for key, values in forecast_values.items()
        },
    } for index, date in enumerate(future_dates)]

    return {
        "frequency": "month",
        "best_model": best_model,
        "selection_metric": "RMSE",
        "holdout": {
            "months": holdout_count,
            "from": holdout_dates[0].strftime("%Y-%m"),
            "to": holdout_dates[-1].strftime("%Y-%m"),
            "strategy": "chronological",
        },
        "evaluation": evaluation,
        "forecast": forecast,
    }
