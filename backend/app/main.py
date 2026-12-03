from fastapi import FastAPI, UploadFile, File, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
import pandas as pd
import numpy as np
import io
import re
import zipfile
from pathlib import Path
from .data import load_sales, normalize, normalize_olist_tables, dataset_info, DATASET_NAME
from .config import APP_MODE
from .forecasting import compare_monthly_models
from .snowflake_service import load_sales_from_snowflake, test_connection

app = FastAPI(title="Enterprise Sales Intelligence API", version="1.1.0", description="UCI Online Retail II sales analytics, customer intelligence and forecasting")
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"], allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$", allow_credentials=True, allow_methods=["*"], allow_headers=["*"])
df = load_sales()
CURRENT_DATASET_NAME = DATASET_NAME


def _quarter_bounds(quarter):
    if not quarter or quarter == "All":
        return None
    if not re.fullmatch(r"\d{4}-Q[1-4]", quarter):
        raise HTTPException(400, "Quarter must use the format YYYY-QN.")
    period = pd.Period(quarter.replace("-Q", "Q"), freq="Q-DEC")
    return period.start_time.normalize(), (period + 1).start_time.normalize()


def source_dataframe(source="local"):
    if source == "local":
        return df
    if source != "snowflake":
        raise HTTPException(400, "Source must be local or snowflake.")
    try:
        return load_sales_from_snowflake()
    except Exception as exc:
        raise HTTPException(503, f"Could not load Snowflake sales data: {exc}") from exc


def filtered(start=None, end=None, region=None, category=None, quarter=None, source="local"):
    x = source_dataframe(source).copy()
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
    try:
        return pd.read_csv(io.BytesIO(content), encoding="utf-8-sig")
    except UnicodeDecodeError:
        return pd.read_csv(io.BytesIO(content), encoding="cp1252")


def _read_upload_frames(filename, content):
    suffix = Path(filename).suffix.lower()
    if suffix == ".csv":
        return [(filename, _read_csv(content))]
    if suffix in {".xlsx", ".xls"}:
        sheets = pd.read_excel(io.BytesIO(content), sheet_name=None)
        return [(f"{filename} {sheet}", frame) for sheet, frame in sheets.items()]
    if suffix == ".zip":
        frames = []
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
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


@app.get("/api/health")
def health(source: str = "local"):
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


@app.get("/api/dataset-info")
def get_dataset_info(source: str = "local"):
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
    x = filtered(start, end, region, category, quarter, source).copy()
    x["sales_order_id"] = x.order_id.where(x.quantity > 0)
    freq = {"week": "W-SUN", "month": "MS", "quarter": "QE-DEC"}[grain]
    g = x.set_index("order_date").resample(freq).agg(revenue=("revenue", "sum"), orders=("sales_order_id", "nunique"), units=("quantity", "sum")).reset_index()
    def label(d):
        return f"{d.year}-Q{((d.month - 1) // 3) + 1}" if grain == "quarter" else d.strftime("%Y-%m" if grain == "month" else "%Y-%m-%d")
    return [{"period": label(r.order_date), "revenue": money(r.revenue), "orders": int(r.orders), "units": int(r.units)} for r in g.itertuples()]


@app.get("/api/products")
def products(start: str | None = None, end: str | None = None, region: str | None = None, category: str | None = None, limit: int = 10, quarter: str | None = None, source: str = "local"):
    x = filtered(start, end, region, category, quarter, source).copy()
    x["sales_order_id"] = x.order_id.where(x.quantity > 0)
    g = x.groupby(["product_name", "category"], dropna=False).agg(revenue=("revenue", "sum"), units=("quantity", "sum"), orders=("sales_order_id", "nunique")).reset_index().sort_values("revenue", ascending=False).head(limit)
    return [{"product": str(r.product_name), "category": str(r.category), "revenue": money(r.revenue), "units": int(r.units), "orders": int(r.orders)} for r in g.itertuples()]


@app.get("/api/regions")
def regions(start: str | None = None, end: str | None = None, region: str | None = None, category: str | None = None, quarter: str | None = None, source: str = "local"):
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
    source = df if source is None else source
    purchases = source[source.quantity > 0].copy()
    if purchases.empty:
        return pd.DataFrame(columns=["customer_id", "recency", "frequency", "monetary", "segment"])
    as_of = source.order_date.max() + pd.Timedelta(days=1)
    activity = purchases.groupby("customer_id").agg(last_purchase=("order_date", "max"), frequency=("order_id", "nunique")).reset_index()
    net_value = source.groupby("customer_id").revenue.sum().rename("monetary")
    g = activity.join(net_value, on="customer_id")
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


@app.get("/api/rfm")
def rfm(limit: int = 100, start: str | None = None, end: str | None = None, region: str | None = None, category: str | None = None, quarter: str | None = None, source: str = "local"):
    g = _rfm_frame(filtered(start, end, region, category, quarter, source)).sort_values("monetary", ascending=False).head(max(1, min(limit, 100000)))
    return [{"customer_id": str(r.customer_id), "recency_days": int(r.recency), "frequency": int(r.frequency), "monetary": money(r.monetary), "segment": r.segment} for r in g.itertuples()]


@app.get("/api/segments")
def segments(start: str | None = None, end: str | None = None, region: str | None = None, category: str | None = None, quarter: str | None = None, source: str = "local"):
    g = _rfm_frame(filtered(start, end, region, category, quarter, source)).groupby("segment").agg(customers=("customer_id", "count"), revenue=("monetary", "sum")).reset_index()
    return [{"segment": r.segment, "customers": int(r.customers), "revenue": money(r.revenue)} for r in g.itertuples()]


@app.get("/api/categories")
def categories(start: str | None = None, end: str | None = None, region: str | None = None, category: str | None = None, quarter: str | None = None, source: str = "local"):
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
        x = filtered(end=(quarter_end - pd.Timedelta(days=1)).strftime("%Y-%m-%d"), region=region, category=category, source=source)
    else:
        x = filtered(start, end, region, category, source=source)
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
        sales = filtered(
            end=(quarter_end - pd.Timedelta(days=1)).strftime("%Y-%m-%d"),
            region=region,
            category=category,
            source=source,
        )
    else:
        sales = filtered(start, end, region, category, source=source)
    return compare_monthly_models(sales, horizon=horizon)


@app.post("/api/upload")
async def upload(file: list[UploadFile] = File(...)):
    global df, CURRENT_DATASET_NAME
    try:
        upload_names = [uploaded.filename or "Uploaded sales dataset" for uploaded in file]
        frames = []
        for uploaded in file:
            filename = uploaded.filename or "sales.csv"
            if _is_auxiliary_olist_file(filename):
                continue
            frames.extend(_read_upload_frames(filename, await uploaded.read()))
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
        df = incoming
        is_olist_bundle = df.source_sheet.eq("Olist e-commerce bundle").any()
        CURRENT_DATASET_NAME = "Olist e-commerce bundle" if is_olist_bundle else (
            upload_names[0] if len(upload_names) == 1 else f"{len(upload_names)} uploaded sales files"
        )
        return {"message": "Dataset loaded successfully", "rows": len(df), "customers": int(df.customer_id.nunique()), "dataset": CURRENT_DATASET_NAME}
    except Exception as exc:
        raise HTTPException(400, str(exc))


@app.get("/api/export")
def export(source: str = "local"):
    buf = io.StringIO()
    source_dataframe(source).to_csv(buf, index=False)
    buf.seek(0)
    filename = "snowflake_sales.csv" if source == "snowflake" else "local_sales.csv"
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv", headers={"Content-Disposition": f"attachment; filename={filename}"})


@app.get("/api/snowflake/status")
def snowflake_status():
    try:
        return test_connection()
    except Exception as exc:
        return {"connected": False, "message": str(exc)}


@app.post("/api/snowflake/reload")
def snowflake_reload():
    try:
        sales = load_sales_from_snowflake(force_refresh=True)
    except Exception as exc:
        raise HTTPException(503, f"Could not reload Snowflake sales data: {exc}") from exc
    return {
        "message": "Snowflake sales data reloaded",
        "rows": len(sales),
        "dataset": "Snowflake sales transactions",
    }
