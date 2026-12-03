# Implementation plan

## Phase 1 — Run the full stack
- Launch with `run_project.ps1`.
- Confirm `/api/health` and frontend dashboard.
- Upload a compatible CSV and validate filters/KPIs.

## Phase 2 — Snowflake integration
- Provision least-privilege role and X-Small auto-suspend warehouse.
- Execute SQL setup scripts.
- Load CSV to RAW using internal stage + COPY INTO.
- Implement Snowflake repository methods for overview, trends, products, regions and RFM.
- Switch API data provider by APP_MODE.

## Phase 3 — Analytics engineering
- Add dbt source declarations and schema tests.
- Build customer/product/date dimensions and sales fact.
- Add incremental models, freshness checks and reconciliation tests.
- Add RFM, cohort retention, churn definitions and margin marts.

## Phase 4 — Forecasting
- Establish time-based train/validation/test splits.
- Compare seasonal-naive, Prophet and XGBoost models.
- Backtest with MAE, RMSE, WAPE and prediction interval coverage.
- Persist model version, forecast date, horizon and predictions.

## Phase 5 — Production readiness
- Add auth/RBAC, secrets management, structured logs, retry policies and API tests.
- Add pipeline monitoring and alerting.
- Document lineage, data dictionary, SLAs and operating procedures.
