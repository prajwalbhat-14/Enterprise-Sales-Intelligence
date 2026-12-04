from contextlib import asynccontextmanager
from threading import Lock
import logging
from tempfile import TemporaryDirectory

from fastapi import FastAPI, UploadFile, File, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
import pandas as pd
import numpy as np
import io
import re
import zipfile
from pathlib import Path, PurePosixPath
from .data import load_sales, normalize, normalize_olist_tables, dataset_info, DATASET_NAME
from .config import APP_MODE
from .duckdb_service import duckdb_service

@asynccontextmanager
async def lifespan(_app):
    duckdb_service.ensure_initialized()
    yield


app = FastAPI(title="Enterprise Sales Intelligence API", version="1.1.0", description="UCI Online Retail II sales analytics, customer intelligence and forecasting", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"], allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$", allow_credentials=True, allow_methods=["*"], allow_headers=["*"])
df: pd.DataFrame | None = None
CURRENT_DATASET_NAME = DATASET_NAME
_LOCAL_SALES_LOCK = Lock()
_LOGGER = logging.getLogger(__name__)
_MAX_BLOB_UPLOAD_BYTES = 256 * 1024 * 1024
_MAX_BLOB_UPLOAD_FILES = 20


def local_sales():
    global df
    if df is None:
        with _LOCAL_SALES_LOCK:
            if df is None:
                df = load_sales()
    return df


def _quarter_bounds(quarter):
    if not quarter or quarter == "All":
        return None
    if not re.fullmatch(r"\d{4}-Q[1-4]", quarter):
        raise HTTPException(400, "Quarter must use the format YYYY-QN.")
    period = pd.Period(quarter.replace("-Q", "Q"), freq="Q-DEC")
    return period.start_time.normalize(), (period + 1).start_time.normalize()


def source_dataframe(source="local"):
    if source == "local":
        return local_sales()
    if source == "duckdb":
        try:
            return duckdb_service.sales()
        except Exception as exc:
            raise HTTPException(503, f"Could not load DuckDB sales data: {exc}") from exc
    if source != "snowflake":
        raise HTTPException(400, "Source must be local, duckdb, or snowflake.")
    try:
        from .snowflake_service import load_sales_from_snowflake

        return load_sales_from_snowflake()
    except Exception as exc:
        raise HTTPException(503, f"Could not load Snowflake sales data: {exc}") from exc


def _duckdb_filter(start=None, end=None, region=None, category=None, quarter=None):
    clauses = ["TRUE"]
    parameters = []
    bounds = _quarter_bounds(quarter)
    if bounds:
        clauses.extend(["order_date >= ?", "order_date < ?"])
        parameters.extend(bounds)
    if start:
        clauses.append("order_date >= ?")
        parameters.append(pd.to_datetime(start))
    if end:
        clauses.append("order_date < ?")
        parameters.append(pd.to_datetime(end) + pd.Timedelta(days=1))
    if region and region != "All":
        clauses.append("region = ?")
        parameters.append(region)
    if category and category != "All":
        clauses.append("category = ?")
        parameters.append(category)
    return " AND ".join(clauses), parameters


def _duckdb_query(sql, start=None, end=None, region=None, category=None, quarter=None):
    where, filter_parameters = _duckdb_filter(start, end, region, category, quarter)
    try:
        return duckdb_service.query_df(sql.format(where=where), filter_parameters)
    except Exception as exc:
        raise HTTPException(503, f"DuckDB analytics query failed: {exc}") from exc


def filtered(start=None, end=None, region=None, category=None, quarter=None, source="local"):
    x = source_dataframe(source)
    bounds = _quarter_bounds(quarter)
    if bounds:
        x = x[(x.order_date >= bounds[0]) & (x.order_date < bounds[1])]
    if start:
        x = x[x.order_date >= pd.to_datetime(start)]
    if end:
        x = x[x.order_date < pd.to_datetime(end) + pd.Timedelta(days=1)]
    if region and region != "All":
        x = x[x.region == region]
    if category and category != "All":
        x = x[x.category == category]
    return x


def money(value):
    return round(float(value or 0), 2)


_OLIST_AUXILIARY_FILES = {
    "olist_geolocation_dataset.csv",
    "olist_sellers_dataset.csv",
    "olist_order_reviews_dataset.csv",
    "olist_order_payments_dataset.csv",
}


def _is_auxiliary_olist_file(filename):
    return Path(filename.replace("\\", "/")).name.lower() in _OLIST_AUXILIARY_FILES


def _read_csv(content):
    source = content if isinstance(content, Path) else io.BytesIO(content)
    try:
        return pd.read_csv(source, encoding="utf-8-sig")
    except UnicodeDecodeError:
        source = content if isinstance(content, Path) else io.BytesIO(content)
        return pd.read_csv(source, encoding="cp1252")


def _read_upload_frames(filename, content):
    suffix = Path(filename).suffix.lower()
    if suffix == ".csv":
        return [(filename, _read_csv(content))]
    if suffix in {".xlsx", ".xls"}:
        source = content if isinstance(content, Path) else io.BytesIO(content)
        sheets = pd.read_excel(source, sheet_name=None)
        return [(f"{filename} {sheet}", frame) for sheet, frame in sheets.items()]
    if suffix == ".zip":
        frames = []
        source = content if isinstance(content, Path) else io.BytesIO(content)
        with zipfile.ZipFile(source) as archive:
            for entry in archive.infolist():
                member_name = entry.filename.replace("\\", "/")
                if entry.is_dir() or _is_auxiliary_olist_file(member_name):
                    continue
                member_suffix = Path(member_name).suffix.lower()
                if member_suffix not in {".csv", ".xlsx", ".xls"}:
                    continue
                member_content = archive.read(entry)
                frames.extend(_read_upload_frames(member_name, member_content))
        return frames
    raise ValueError("Upload CSV, Excel, or ZIP files containing sales data.")


class BlobUploadFile(BaseModel):
    pathname: str
    filename: str


class BlobUploadRequest(BaseModel):
    files: list[BlobUploadFile]


def _process_upload_frames(upload_names, frames):
    global df, CURRENT_DATASET_NAME
    if not frames:
        raise ValueError("No sales data was found. For the Olist dataset, upload its orders and order-items files together.")
    incoming = normalize_olist_tables(frames)
    if incoming is None:
        incoming = pd.concat(
            [normalize(frame, source_sheet=source) for source, frame in frames],
            ignore_index=True,
        )
    if incoming.empty:
        raise ValueError("No usable sales rows found. Check the sales date, customer, product, quantity, and price columns.")
    with _LOCAL_SALES_LOCK:
        df = incoming
        is_olist_bundle = df.source_sheet.eq("Olist e-commerce bundle").any()
        CURRENT_DATASET_NAME = "Olist e-commerce bundle" if is_olist_bundle else (
            upload_names[0] if len(upload_names) == 1 else f"{len(upload_names)} uploaded sales files"
        )
        return {
            "message": "Dataset loaded successfully",
            "rows": len(df),
            "customers": int(df.customer_id.nunique()),
            "dataset": CURRENT_DATASET_NAME,
        }


@app.get("/api/health")
def health(source: str = "local"):
    if source == "duckdb":
        try:
            status = duckdb_service.status()
        except Exception as exc:
            raise HTTPException(503, f"Could not connect to DuckDB: {exc}") from exc
        return {
            "status": "healthy",
            "source": source,
            "mode": "duckdb",
            "rows": status["rows"],
            "dataset": "UCI Online Retail II",
            "database": status["database"],
            "database_path": status["path"],
            "connected": status["connected"],
            "currency": "GBP",
        }
    sales = source_dataframe(source)
    if source == "snowflake":
        mode = "snowflake"
        dataset_name = "Snowflake sales transactions"
    else:
        mode = "uci_dataset" if CURRENT_DATASET_NAME == DATASET_NAME else "uploaded_dataset"
        dataset_name = CURRENT_DATASET_NAME
    return {
        "status": "healthy",
        "source": source,
        "mode": mode,
        "rows": len(sales),
        "dataset": dataset_name,
        "currency": "GBP",
    }


@app.get("/api/ready")
def ready():
    return {"status": "ready"}


@app.get("/api/dataset-info")
def get_dataset_info(source: str = "local"):
    if source == "duckdb":
        try:
            return duckdb_service.dataset_info()
        except Exception as exc:
            raise HTTPException(503, f"Could not read DuckDB dataset information: {exc}") from exc
    sales = source_dataframe(source)
    info = dataset_info(sales)
    info["dataset_name"] = (
        "Snowflake sales transactions" if source == "snowflake" else CURRENT_DATASET_NAME
    )
    return info


@app.get("/api/filters")
def filters(grain: str = "month", source: str = "local"):
    if grain not in {"week", "month", "quarter"}:
        raise HTTPException(400, "Grain must be week, month, or quarter.")
    if source == "duckdb":
        try:
            dimensions = duckdb_service.query_df(
                """
                SELECT DISTINCT region, category FROM sales_transactions
                ORDER BY region, category
                """
            )
            bounds = duckdb_service.execute(
                "SELECT MIN(order_date), MAX(order_date) FROM sales_transactions"
            )[0]
            period_frequency = {"week": "week", "month": "month", "quarter": "quarter"}[grain]
            periods = duckdb_service.query_df(
                f"""
                SELECT DISTINCT DATE_TRUNC('{period_frequency}', order_date)::DATE AS period
                FROM sales_transactions
                ORDER BY period DESC
                """
            )["period"]
            quarters = duckdb_service.query_df(
                """
                SELECT DISTINCT DATE_TRUNC('quarter', order_date)::DATE AS period
                FROM sales_transactions
                ORDER BY period DESC
                """
            )["period"]
        except Exception as exc:
            raise HTTPException(503, f"Could not query DuckDB filters: {exc}") from exc

        period_options = []
        pandas_frequency = {"week": "W-SUN", "month": "M", "quarter": "Q-DEC"}[grain]
        for value in periods:
            period = pd.Timestamp(value).to_period(pandas_frequency)
            start_time = period.start_time
            end_time = period.end_time
            if grain == "week":
                option_value = str(start_time.date())
                label = f"Week of {start_time.strftime('%b %d, %Y')}"
            elif grain == "quarter":
                option_value = f"{period.year}-Q{period.quarter}"
                label = f"Q{period.quarter} {period.year}"
            else:
                option_value = period.strftime("%Y-%m")
                label = period.strftime("%b %Y")
            period_options.append({
                "value": option_value,
                "label": label,
                "start": str(start_time.date()),
                "end": str(end_time.date()),
            })
        quarter_options = []
        for value in quarters:
            period = pd.Timestamp(value).to_period("Q-DEC")
            quarter_options.append({
                "value": f"{period.year}-Q{period.quarter}",
                "label": f"Q{period.quarter} {period.year}",
                "start": str(period.start_time.date()),
                "end": str(period.end_time.date()),
            })
        return {
            "regions": ["All"] + sorted(dimensions.region.dropna().astype(str).unique().tolist()),
            "categories": ["All"] + sorted(dimensions.category.dropna().astype(str).unique().tolist()),
            "grain": grain,
            "source": source,
            "periods": period_options,
            "quarters": quarter_options,
            "min_date": str(pd.Timestamp(bounds[0]).date()),
            "max_date": str(pd.Timestamp(bounds[1]).date()),
            "dataset_name": "UCI Online Retail II",
        }
    sales = source_dataframe(source)
    quarters = sorted(sales.order_date.dt.to_period("Q").dropna().unique(), reverse=True)
    period_frequency = {"week": "W-SUN", "month": "M", "quarter": "Q-DEC"}[grain]
    periods = sorted(sales.order_date.dt.to_period(period_frequency).dropna().unique(), reverse=True)
    period_options = []
    for period in periods:
        start = period.start_time
        end = period.end_time
        if grain == "week":
            value = str(start.date())
            label = f"Week of {start.strftime('%b %d, %Y')}"
        elif grain == "quarter":
            value = f"{period.year}-Q{period.quarter}"
            label = f"Q{period.quarter} {period.year}"
        else:
            value = period.strftime("%Y-%m")
            label = period.strftime("%b %Y")
        period_options.append({
            "value": value,
            "label": label,
            "start": str(start.date()),
            "end": str(end.date()),
        })
    return {
        "regions": ["All"] + sorted(sales.region.dropna().astype(str).unique().tolist()),
        "categories": ["All"] + sorted(sales.category.dropna().astype(str).unique().tolist()),
        "grain": grain,
        "source": source,
        "periods": period_options,
        "quarters": [{
            "value": f"{value.year}-Q{value.quarter}",
            "label": f"Q{value.quarter} {value.year}",
            "start": str(value.start_time.date()),
            "end": str(value.end_time.date()),
        } for value in quarters],
        "min_date": str(sales.order_date.min().date()),
        "max_date": str(sales.order_date.max().date()),
        "dataset_name": "Snowflake sales transactions" if source == "snowflake" else CURRENT_DATASET_NAME,
    }


@app.get("/api/overview")
def overview(start: str | None = None, end: str | None = None, region: str | None = None, category: str | None = None, quarter: str | None = None, source: str = "local"):
    if source == "duckdb":
        result = _duckdb_query(
            """
            SELECT COALESCE(SUM(revenue), 0) AS revenue,
                   COUNT(DISTINCT order_id) FILTER (WHERE quantity > 0) AS orders,
                   COUNT(DISTINCT customer_id) FILTER (WHERE quantity > 0) AS customers,
                   COALESCE(SUM(quantity), 0) AS units_sold,
                   -COALESCE(SUM(revenue) FILTER (WHERE quantity < 0), 0) AS returns_value
            FROM sales_transactions WHERE {where}
            """,
            start, end, region, category, quarter,
        ).iloc[0]
        previous_revenue = 0
        if start and end:
            previous_start = (
                pd.to_datetime(start)
                - pd.Timedelta(days=(pd.to_datetime(end) - pd.to_datetime(start)).days + 1)
            ).strftime("%Y-%m-%d")
            previous = _duckdb_query(
                "SELECT COALESCE(SUM(revenue), 0) AS revenue FROM sales_transactions WHERE {where}",
                previous_start, start, region, category, quarter,
            )
            previous_revenue = float(previous.iloc[0].revenue)
        revenue = float(result.revenue)
        orders = int(result.orders)
        return {
            "revenue": money(revenue),
            "orders": orders,
            "customers": int(result.customers),
            "average_order_value": money(revenue / max(orders, 1)),
            "revenue_change_pct": round((revenue - previous_revenue) / abs(previous_revenue) * 100, 2) if previous_revenue else None,
            "gross_margin_pct": None,
            "units_sold": int(result.units_sold),
            "currency": "GBP",
            "returns_value": money(result.returns_value),
        }
    x = filtered(start, end, region, category, quarter, source)
    positive = x[x.quantity > 0]
    prev = filtered((pd.to_datetime(start) - pd.Timedelta(days=(pd.to_datetime(end) - pd.to_datetime(start)).days + 1)).strftime("%Y-%m-%d") if start and end else None, start, region, category, quarter, source) if start and end else x.iloc[0:0]
    revenue = x.revenue.sum()
    orders = positive.order_id.nunique()
    customers = positive.customer_id.nunique()
    aov = revenue / max(orders, 1)
    prev_rev = prev.revenue.sum() if len(prev) else 0
    return {"revenue": money(revenue), "orders": int(orders), "customers": int(customers), "average_order_value": money(aov),
            "revenue_change_pct": round((revenue - prev_rev) / abs(prev_rev) * 100, 2) if prev_rev else None,
            "gross_margin_pct": None, "units_sold": int(x.quantity.sum()), "currency": "GBP",
            "returns_value": money(-x.loc[x.quantity < 0, "revenue"].sum())}


@app.get("/api/revenue-trend")
def revenue_trend(start: str | None = None, end: str | None = None, region: str | None = None, category: str | None = None, grain: str = "month", quarter: str | None = None, source: str = "local"):
    if grain not in {"week", "month", "quarter"}:
        raise HTTPException(400, "Grain must be week, month, or quarter.")
    if source == "duckdb":
        period_expression = (
            "DATE_TRUNC('week', order_date) + INTERVAL 6 DAY"
            if grain == "week"
            else f"DATE_TRUNC('{grain}', order_date)"
        )
        grouped = _duckdb_query(
            f"""
            SELECT ({period_expression})::DATE AS period,
                   SUM(revenue) AS revenue,
                   COUNT(DISTINCT order_id) FILTER (WHERE quantity > 0) AS orders,
                   SUM(quantity) AS units
            FROM sales_transactions WHERE {{where}}
            GROUP BY period ORDER BY period
            """,
            start, end, region, category, quarter,
        )
        if grouped.empty:
            return []
        frequency = {"week": "W-SUN", "month": "MS", "quarter": "QS-JAN"}[grain]
        grouped_by_period = {
            pd.Timestamp(row.period): row
            for row in grouped.itertuples()
        }
        periods = pd.date_range(
            min(grouped_by_period),
            max(grouped_by_period),
            freq=frequency,
        )
        results = []
        for period in periods:
            row = grouped_by_period.get(period)
            results.append({
                "period": (
                    f"{period.year}-Q{((period.month - 1) // 3) + 1}"
                    if grain == "quarter"
                    else period.strftime("%Y-%m" if grain == "month" else "%Y-%m-%d")
                ),
                "revenue": money(row.revenue) if row is not None else 0,
                "orders": int(row.orders) if row is not None else 0,
                "units": int(row.units) if row is not None else 0,
            })
        return results
    x = filtered(start, end, region, category, quarter, source).copy()
    x["sales_order_id"] = x.order_id.where(x.quantity > 0)
    freq = {"week": "W-SUN", "month": "MS", "quarter": "QE-DEC"}[grain]
    g = x.set_index("order_date").resample(freq).agg(revenue=("revenue", "sum"), orders=("sales_order_id", "nunique"), units=("quantity", "sum")).reset_index()
    def label(d):
        return f"{d.year}-Q{((d.month - 1) // 3) + 1}" if grain == "quarter" else d.strftime("%Y-%m" if grain == "month" else "%Y-%m-%d")
    return [{"period": label(r.order_date), "revenue": money(r.revenue), "orders": int(r.orders), "units": int(r.units)} for r in g.itertuples()]


@app.get("/api/products")
def products(start: str | None = None, end: str | None = None, region: str | None = None, category: str | None = None, limit: int = 10, quarter: str | None = None, source: str = "local"):
    if source == "duckdb":
        result_limit = max(1, min(limit, 100000))
        result = _duckdb_query(
            f"""
            SELECT product_name, category, SUM(revenue) AS revenue, SUM(quantity) AS units,
                   COUNT(DISTINCT order_id) FILTER (WHERE quantity > 0) AS orders
            FROM sales_transactions WHERE {{where}}
            GROUP BY product_name, category
            ORDER BY revenue DESC LIMIT {result_limit}
            """,
            start, end, region, category, quarter,
        )
        return [{
            "product": str(row.product_name),
            "category": str(row.category),
            "revenue": money(row.revenue),
            "units": int(row.units),
            "orders": int(row.orders),
        } for row in result.itertuples()]
    x = filtered(start, end, region, category, quarter, source).copy()
    x["sales_order_id"] = x.order_id.where(x.quantity > 0)
    g = x.groupby(["product_name", "category"], dropna=False).agg(revenue=("revenue", "sum"), units=("quantity", "sum"), orders=("sales_order_id", "nunique")).reset_index().sort_values("revenue", ascending=False).head(limit)
    return [{"product": str(r.product_name), "category": str(r.category), "revenue": money(r.revenue), "units": int(r.units), "orders": int(r.orders)} for r in g.itertuples()]


@app.get("/api/regions")
def regions(start: str | None = None, end: str | None = None, region: str | None = None, category: str | None = None, quarter: str | None = None, source: str = "local"):
    if source == "duckdb":
        result = _duckdb_query(
            """
            SELECT region, city, SUM(revenue) AS revenue,
                   COUNT(DISTINCT order_id) FILTER (WHERE quantity > 0) AS orders,
                   COUNT(DISTINCT customer_id) FILTER (WHERE quantity > 0) AS customers
            FROM sales_transactions WHERE {where}
            GROUP BY region, city ORDER BY revenue DESC
            """,
            start, end, region, category, quarter,
        )
        return [{
            "region": str(row.region),
            "city": str(row.city),
            "location": (
                f"{str(row.city).title()}, {row.region}"
                if str(row.city).casefold() not in {"", "unknown", "nan", "none"}
                else str(row.region)
            ),
            "revenue": money(row.revenue),
            "orders": int(row.orders),
            "customers": int(row.customers),
        } for row in result.itertuples()]
    x = filtered(start, end, region, category, quarter, source).copy()
    if "city" not in x.columns:
        x["city"] = "Unknown"
    x["sales_order_id"] = x.order_id.where(x.quantity > 0)
    x["sales_customer_id"] = x.customer_id.where(x.quantity > 0)
    g = x.groupby(["region", "city"], dropna=False).agg(
        revenue=("revenue", "sum"),
        orders=("sales_order_id", "nunique"),
        customers=("sales_customer_id", "nunique"),
    ).reset_index().sort_values("revenue", ascending=False)
    result = []
    for row in g.itertuples():
        state = str(row.region)
        city = str(row.city)
        city_label = city if city.casefold() not in {"", "unknown", "nan", "none"} else None
        location = f"{city_label.title()}, {state}" if city_label else state
        result.append({
            "region": state,
            "city": city,
            "location": location,
            "revenue": money(row.revenue),
            "orders": int(row.orders),
            "customers": int(row.customers),
        })
    return result


def _rfm_frame(source=None):
    source = local_sales() if source is None else source
    purchases = source[source.quantity > 0].copy()
    if purchases.empty:
        return pd.DataFrame(columns=["customer_id", "recency", "frequency", "monetary", "segment"])
    as_of = source.order_date.max() + pd.Timedelta(days=1)
    activity = purchases.groupby("customer_id").agg(last_purchase=("order_date", "max"), frequency=("order_id", "nunique")).reset_index()
    net_value = source.groupby("customer_id").revenue.sum().rename("monetary")
    return _score_rfm(activity.join(net_value, on="customer_id"), as_of)


def _score_rfm(g, as_of):
    if g.empty:
        return pd.DataFrame(columns=["customer_id", "recency", "frequency", "monetary", "segment"])
    g = g.copy()
    g["recency"] = (as_of - g.last_purchase).dt.days
    for col in ["frequency", "monetary"]:
        try:
            g[col + "_score"] = pd.qcut(g[col].rank(method="first"), 5, labels=[1, 2, 3, 4, 5]).astype(int)
        except ValueError:
            g[col + "_score"] = 3
    try:
        g["recency_score"] = pd.qcut((-g.recency).rank(method="first"), 5, labels=[1, 2, 3, 4, 5]).astype(int)
    except ValueError:
        g["recency_score"] = 3
    g["segment"] = np.select([
        (g.recency_score >= 4) & (g.frequency_score >= 4),
        (g.monetary_score >= 4) & (g.frequency_score >= 3),
        g.recency_score <= 2,
        g.frequency_score <= 2,
    ], ["Champions", "Loyal Customers", "At Risk", "New / Low Frequency"], default="Potential Loyalists")
    return g


def _duckdb_rfm_frame(start=None, end=None, region=None, category=None, quarter=None):
    metrics = _duckdb_query(
        """
        SELECT customer_id,
               MAX(order_date) FILTER (WHERE quantity > 0) AS last_purchase,
               COUNT(DISTINCT order_id) FILTER (WHERE quantity > 0) AS frequency,
               SUM(revenue) AS monetary,
               MAX(MAX(order_date)) OVER () AS source_max
        FROM sales_transactions
        WHERE {where} AND customer_id IS NOT NULL
        GROUP BY customer_id
        HAVING COUNT(DISTINCT order_id) FILTER (WHERE quantity > 0) > 0
        """,
        start, end, region, category, quarter,
    )
    if metrics.empty:
        return _score_rfm(metrics, pd.Timestamp.now())
    as_of = pd.Timestamp(metrics.source_max.iloc[0]) + pd.Timedelta(days=1)
    return _score_rfm(metrics.drop(columns=["source_max"]), as_of)


@app.get("/api/rfm")
def rfm(limit: int = 100, start: str | None = None, end: str | None = None, region: str | None = None, category: str | None = None, quarter: str | None = None, source: str = "local"):
    g = (
        _duckdb_rfm_frame(start, end, region, category, quarter)
        if source == "duckdb"
        else _rfm_frame(filtered(start, end, region, category, quarter, source))
    ).sort_values("monetary", ascending=False).head(max(1, min(limit, 100000)))
    return [{"customer_id": str(r.customer_id), "recency_days": int(r.recency), "frequency": int(r.frequency), "monetary": money(r.monetary), "segment": r.segment} for r in g.itertuples()]


@app.get("/api/segments")
def segments(start: str | None = None, end: str | None = None, region: str | None = None, category: str | None = None, quarter: str | None = None, source: str = "local"):
    customer_metrics = (
        _duckdb_rfm_frame(start, end, region, category, quarter)
        if source == "duckdb"
        else _rfm_frame(filtered(start, end, region, category, quarter, source))
    )
    g = customer_metrics.groupby("segment").agg(customers=("customer_id", "count"), revenue=("monetary", "sum")).reset_index()
    return [{"segment": r.segment, "customers": int(r.customers), "revenue": money(r.revenue)} for r in g.itertuples()]


@app.get("/api/categories")
def categories(start: str | None = None, end: str | None = None, region: str | None = None, category: str | None = None, quarter: str | None = None, source: str = "local"):
    if source == "duckdb":
        result = _duckdb_query(
            """
            SELECT category, SUM(revenue) AS revenue, SUM(quantity) AS units,
                   COUNT(DISTINCT order_id) FILTER (WHERE quantity > 0) AS orders,
                   COUNT(DISTINCT product_id) AS products
            FROM sales_transactions WHERE {where}
            GROUP BY category ORDER BY revenue DESC
            """,
            start, end, region, category, quarter,
        )
        return [{
            "category": str(row.category),
            "revenue": money(row.revenue),
            "units": int(row.units),
            "orders": int(row.orders),
            "products": int(row.products),
        } for row in result.itertuples()]
    x = filtered(start, end, region, category, quarter, source).copy()
    x["sales_order_id"] = x.order_id.where(x.quantity > 0)
    g = x.groupby("category").agg(
        revenue=("revenue", "sum"),
        units=("quantity", "sum"),
        orders=("sales_order_id", "nunique"),
        products=("product_id", "nunique"),
    ).reset_index().sort_values("revenue", ascending=False)
    return [{"category": str(r.category), "revenue": money(r.revenue), "units": int(r.units), "orders": int(r.orders), "products": int(r.products)} for r in g.itertuples()]


@app.get("/api/forecast")
def forecast(horizon: int = 6, start: str | None = None, end: str | None = None, region: str | None = None, category: str | None = None, quarter: str | None = None, grain: str = "month", source: str = "local"):
    if grain not in {"week", "month", "quarter"}:
        raise HTTPException(400, "Grain must be week, month, or quarter.")
    if quarter and quarter != "All":
        _, quarter_end = _quarter_bounds(quarter)
        end = (quarter_end - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
        start = None
        quarter = None
    if source == "duckdb":
        period_expression = {
            "week": "DATE_TRUNC('week', order_date) + INTERVAL 6 DAY",
            "month": "DATE_TRUNC('month', order_date)",
            "quarter": "DATE_TRUNC('quarter', order_date + INTERVAL 1 MONTH) - INTERVAL 1 MONTH",
        }[grain]
        x = _duckdb_query(
            f"""
            SELECT ({period_expression})::DATE AS order_date,
                   SUM(revenue) AS revenue
            FROM sales_transactions WHERE {{where}}
            GROUP BY order_date ORDER BY order_date
            """,
            start, end, region, category, quarter,
        )
    else:
        x = filtered(start, end, region, category, quarter, source=source)
    frequency = {"week": "W-SUN", "month": "MS", "quarter": "QS-DEC"}[grain]
    x = x.set_index("order_date").resample(frequency).revenue.sum().reset_index()
    x.columns = ["ds", "y"]
    if len(x) < 4:
        return []
    # Transparent baseline forecast; Prophet/XGBoost can replace this in the ML milestone.
    x["t"] = np.arange(len(x))
    coef = np.polyfit(x.t, x.y, 1)
    future = np.arange(len(x), len(x) + max(1, min(horizon, 18)))
    vals = np.maximum(0, np.polyval(coef, future))
    def period_label(index):
        if grain == "week":
            return (x.ds.max() + pd.Timedelta(weeks=index + 1)).strftime("%Y-%m-%d")
        offset = 3 * (index + 1) if grain == "quarter" else index + 1
        period = x.ds.max() + pd.DateOffset(months=offset)
        return f"{period.year}-Q{((period.month - 1) // 3) + 1}" if grain == "quarter" else period.strftime("%Y-%m")

    return [{"period": period_label(i), "forecast": money(v), "lower": money(v * .85), "upper": money(v * 1.15)} for i, v in enumerate(vals)]


@app.get("/api/forecast-comparison")
def forecast_comparison(
    horizon: int = 6,
    start: str | None = None,
    end: str | None = None,
    region: str | None = None,
    category: str | None = None,
    quarter: str | None = None,
    source: str = "local",
):
    if quarter and quarter != "All":
        _, quarter_end = _quarter_bounds(quarter)
        end = (quarter_end - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
        start = None
        quarter = None
    if source == "duckdb":
        sales = _duckdb_query(
            """
            SELECT DATE_TRUNC('month', order_date)::DATE AS order_date,
                   region, SUM(revenue) AS revenue
            FROM sales_transactions WHERE {where}
            GROUP BY order_date, region ORDER BY region, order_date
            """,
            start, end, region, category, quarter,
        )
    else:
        sales = filtered(start, end, region, category, quarter, source=source)
    from .forecasting import compare_monthly_models

    return compare_monthly_models(sales, horizon=horizon)


@app.post("/api/upload")
async def upload(file: list[UploadFile] = File(...)):
    try:
        upload_names = [uploaded.filename or "Uploaded sales dataset" for uploaded in file]
        frames = []
        for uploaded in file:
            filename = uploaded.filename or "sales.csv"
            if _is_auxiliary_olist_file(filename):
                continue
            frames.extend(_read_upload_frames(filename, await uploaded.read()))
        return _process_upload_frames(upload_names, frames)
    except Exception as exc:
        raise HTTPException(400, str(exc))


@app.post("/api/upload-from-blob")
async def upload_from_blob(request: BlobUploadRequest):
    if not request.files:
        raise HTTPException(400, "Upload at least one file.")
    if len(request.files) > _MAX_BLOB_UPLOAD_FILES:
        raise HTTPException(413, f"Upload no more than {_MAX_BLOB_UPLOAD_FILES} files at once.")

    upload_names = []
    for item in request.files:
        filename = PurePosixPath(item.filename.replace("\\", "/")).name
        parts = item.pathname.split("/")
        if (
            not filename
            or len(parts) != 3
            or parts[0] != "uploads"
            or re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", parts[1], re.IGNORECASE) is None
            or parts[2] != filename
        ):
            raise HTTPException(400, "Invalid temporary upload path or filename.")
        if Path(filename).suffix.lower() not in {".csv", ".xlsx", ".xls", ".zip"}:
            raise HTTPException(400, "Upload CSV, Excel, or ZIP files containing sales data.")
        upload_names.append(filename)

    try:
        from vercel import blob
    except ImportError as exc:
        raise HTTPException(503, "Vercel Blob support is not installed on this backend.") from exc

    with TemporaryDirectory() as temp_dir:
        frames = []
        total_bytes = 0
        try:
            for item in request.files:
                try:
                    metadata = await blob.head_blob(item.pathname)
                except blob.BlobNotFoundError as exc:
                    raise HTTPException(404, "A temporary uploaded file could not be found.") from exc
                total_bytes += metadata.size
                if total_bytes > _MAX_BLOB_UPLOAD_BYTES:
                    raise HTTPException(413, "The combined upload size exceeds 256 MiB.")

            downloaded_bytes = 0
            for index, item in enumerate(request.files):
                filename = upload_names[index]
                if _is_auxiliary_olist_file(filename):
                    continue
                target = Path(temp_dir) / f"{index}{Path(filename).suffix.lower()}"
                try:
                    async with blob.stream_blob(item.pathname, access="private") as download:
                        if download.metadata.size and download.metadata.size > _MAX_BLOB_UPLOAD_BYTES:
                            raise HTTPException(413, "An uploaded file exceeds 256 MiB.")
                        with target.open("wb") as output:
                            async for chunk in download:
                                downloaded_bytes += len(chunk)
                                if downloaded_bytes > _MAX_BLOB_UPLOAD_BYTES:
                                    raise HTTPException(413, "The combined upload size exceeds 256 MiB.")
                                output.write(chunk)
                except blob.BlobNotFoundError as exc:
                    raise HTTPException(404, "A temporary uploaded file could not be found.") from exc
                frames.extend(_read_upload_frames(filename, target))

            try:
                return _process_upload_frames(upload_names, frames)
            except (ValueError, zipfile.BadZipFile, pd.errors.ParserError, pd.errors.EmptyDataError) as exc:
                raise HTTPException(400, str(exc)) from exc
        except blob.BlobCredentialsError as exc:
            raise HTTPException(503, "Private Vercel Blob storage is not connected to this deployment.") from exc
        except blob.BlobError as exc:
            raise HTTPException(502, f"Could not retrieve the uploaded file from private Blob storage: {exc}") from exc
        finally:
            try:
                await blob.delete_blob([item.pathname for item in request.files])
            except blob.BlobError:
                _LOGGER.exception("Could not delete temporary Vercel Blob uploads after import.")


@app.get("/api/export")
def export(source: str = "local"):
    buf = io.StringIO()
    source_dataframe(source).to_csv(buf, index=False)
    buf.seek(0)
    filename = (
        "snowflake_sales.csv" if source == "snowflake"
        else "duckdb_sales.csv" if source == "duckdb"
        else "local_sales.csv"
    )
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv", headers={"Content-Disposition": f"attachment; filename={filename}"})


@app.get("/api/snowflake/status")
def snowflake_status():
    try:
        from .snowflake_service import test_connection

        return test_connection()
    except Exception as exc:
        return {"connected": False, "message": str(exc)}


@app.post("/api/snowflake/reload")
def snowflake_reload():
    try:
        from .snowflake_service import load_sales_from_snowflake

        sales = load_sales_from_snowflake(force_refresh=True)
    except Exception as exc:
        raise HTTPException(503, f"Could not reload Snowflake sales data: {exc}") from exc
    return {
        "message": "Snowflake sales data reloaded",
        "rows": len(sales),
        "dataset": "Snowflake sales transactions",
    }
