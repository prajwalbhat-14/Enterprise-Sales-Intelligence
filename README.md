# Enterprise Sales Intelligence Platform

An advanced sales analytics application powered by the **UCI Online Retail II** dataset, FastAPI, React/Vite, Pandas and Snowflake-ready SQL/dbt assets.

## Data sources

This project uses datasets selected from these public sources:

- [Online Retail II](https://archive.ics.uci.edu/dataset/502/online+retail+ii) — UCI Machine Learning Repository. This is the bundled default dataset, provided as `backend/data/online_retail_II.xlsx` with a pre-normalized CSV cache.
- [Brazilian E-Commerce Public Dataset by Olist](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce) — Kaggle. Its related CSV tables are used as sample/reference data for the multi-file upload workflow; they are joined during upload and are not the bundled default dataset.

## UCI dataset integration

The project bundles `backend/data/online_retail_II.xlsx`. Both source sheets are loaded:

- `Year 2009-2010`
- `Year 2010-2011`

The source fields are Invoice, StockCode, Description, Quantity, InvoiceDate, Price, Customer ID and Country. The application maps these to the common sales schema:

| UCI field | Application field |
|---|---|
| Invoice | order_id |
| StockCode | product_id |
| Description | product_name |
| Quantity | quantity |
| InvoiceDate | order_date |
| Price | unit_price |
| Customer ID | customer_id |
| Country | region |

### Data handling rules

- Cancelled invoices (invoice identifiers beginning with `C`) are excluded from the sales fact dataset.
- Non-cancelled negative-quantity lines are retained as returns so revenue is net of returns.
- Rows without a usable date, customer, invoice, product, non-zero quantity or positive unit price are excluded.
- Currency is GBP, matching the source's UK retail prices.
- The source does **not** provide product categories or unit costs. Missing categories are inferred heuristically from product descriptions; gross margin/profit is not calculated or fabricated.
- The repository includes the original workbook. On first launch, the app normalizes it and creates a local CSV cache and report in `backend/data/`; these generated files are excluded from Git. The first launch can take several minutes, while subsequent launches use the cache. Delete the generated cache and report only if you want to rebuild them from the workbook.

## Run on Windows

Requirements: Python 3.10–3.15 and Node.js 20+. Backend dependency pins select compatible releases for each Python minor version.

The backend declares compatibility with Python 3.10–3.15. The GitHub Actions smoke-test matrix covers each minor version; this workspace has been validated on Python 3.15, while the other versions await CI validation.

1. Extract the project ZIP.
2. Open PowerShell in the extracted `enterprise-sales-intelligence` folder.
3. Run:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\run_project.ps1
```

The launcher creates the backend virtual environment, installs dependencies, starts FastAPI and React/Vite, waits for the API, and opens the browser.

- Frontend: http://127.0.0.1:5173
- Backend: http://127.0.0.1:8000
- API docs: http://127.0.0.1:8000/docs
- Dataset metadata: http://127.0.0.1:8000/api/dataset-info

The normalized CSV cache is generated locally on first launch and makes subsequent startups faster. Creating it from the original Excel workbook can take several minutes.

## Large uploads on Vercel

Local development continues to upload files directly to FastAPI. In production, the browser uploads files directly to a **private Vercel Blob store**, then the backend streams them for import. This avoids Vercel's request-body limit; uploads are limited to 256 MiB per batch and temporary blobs are deleted after import (with a one-day expiry as a fallback).

Before deploying this flow:

1. In the Vercel project, create or connect a Blob store with **Private** access for Production and Preview.
2. Keep Vercel Deployment Protection enabled for the deployment. The short-lived upload-URL endpoint relies on that protection to authenticate users; do not make the endpoint public without adding application-level authentication.
3. Redeploy after connecting the store so Vercel provides `BLOB_STORE_ID` and `VERCEL_OIDC_TOKEN` to the Node upload service and Python backend.

Vercel supplies a server-only Blob read-write token to the production and preview services. The token is used to issue short-lived, path- and size-limited upload URLs and to stream/delete temporary files; it is never sent to the browser. Existing local CSV/XLSX/ZIP uploads are unchanged.
The Vercel backend image builds its normalized dataset and DuckDB database from the tracked UCI workbook; generated local cache files are not required in Git.

## Main capabilities

- Executive revenue, orders, customer and average order value KPIs
- Dedicated overview, product, customer, forecast, and business-insights sections with revenue, product, category, segment, and customer-value charts
- Region and product-category filters plus one weekly/monthly/quarterly period selector applied across dashboard analysis
- Monthly, quarterly and weekly revenue trends
- Country-level performance (Country is the source's geographic field)
- City-and-state performance when customer city data is available
- Product performance with description-derived product families when the source has no category field
- RFM customer segmentation
- Monthly Linear Regression, Prophet and XGBoost revenue forecasts with chronological holdout MAE, RMSE, MAPE, sMAPE, WAPE, MASE and bias comparison
- Consistent model colors across forecast views, with separate absolute-error, percentage-error and scaled-error comparisons
- XGBoost features for revenue lags, rolling averages, month, quarter and region
- Interval-aware linear baseline forecasts by week, month or quarter
- Single or multiple CSV/XLSX uploads, ZIP archives, and automatic joins for the Olist orders/items/products/customers/category tables
- Weekly, monthly, and quarterly trend and forecast intervals
- Normalized CSV export
- Selectable Local or Snowflake dashboard data source; filters and analytics work with either source
- DuckDB-backed UCI analytics using `backend/data/sales_intelligence.duckdb`; Snowflake remains available as a separate source
- Snowflake SQL setup, analytics views and dbt staging model examples

## Snowflake setup

Run the SQL scripts in order from Snowsight:

1. `snowflake/01_database_setup.sql`
2. `snowflake/02_raw_sales_table.sql`
3. `snowflake/03_analytics_views.sql`
4. `snowflake/04_load_uci_dataset.sql`

To create the normalized CSV for Snowflake staging:

```powershell
.\backend\.venv\Scripts\python.exe .\scripts\prepare_dataset.py
```

Then upload `backend/data/uci_online_retail_ii_normalized.csv` to an internal Snowflake stage and load it into `SALES_INTELLIGENCE.RAW.SALES_TRANSACTIONS`. Configure `backend/.env` using `.env.example` with the Snowflake account, user, password, warehouse, database, schema and role, then restart the backend.

Select **Snowflake** in the dashboard data-source selector to use rows from `SALES_INTELLIGENCE.RAW.SALES_TRANSACTIONS`. The backend caches the loaded rows in memory for up to five minutes; the dashboard refresh button reloads them from Snowflake. If Snowflake is unavailable or the table has no data, the dashboard reports the error rather than silently switching to local data. Uploading a file replaces the Local dataset and switches the selector back to Local.

## DuckDB setup

DuckDB is installed with the backend dependencies. On backend startup, the application checks `backend/data/sales_intelligence.duckdb` and its `sales_transactions` table. If the table is missing, it imports the existing `backend/data/uci_online_retail_ii_normalized.csv` once; subsequent startups reuse the database and validate its schema and contents without reloading the CSV. Dashboard analytics for **DuckDB (Local)** run against that database. The selected source is saved in browser local storage.

The database file is generated locally and excluded from Git. To install or refresh backend dependencies manually:

```powershell
.\backend\.venv\Scripts\python.exe -m pip install -r .\backend\requirements.txt
```

The source selector retains **Local dataset** for uploads, alongside **DuckDB (Local)** and **Snowflake**. DuckDB status and dataset details are shown in the existing dashboard.

## Important implementation status

The dashboard defaults to the local normalized UCI dataset and can also use its DuckDB database or the Snowflake raw sales table. Local and Snowflake analytics continue using the existing backend behavior; DuckDB dashboard aggregates are queried in SQL, with the monthly summary passed to the existing forecast models. The Snowflake analytical views and dbt models are available for warehouse-side analysis but are not queried directly by the dashboard. The Forecast section keeps a transparent Linear Regression baseline and compares it with Prophet and XGBoost on a chronological monthly holdout; the lowest holdout RMSE is highlighted. At least 18 monthly periods are required for that model comparison. The UCI source does not include product categories, so missing categories are inferred heuristically from product descriptions; uploaded category values are retained. Gross margin analysis still requires cost reference data.
