"""Dataset loading and normalization for UCI Online Retail II.

The original workbook contains two sheets (2009-2010 and 2010-2011).
We preserve invoice/product/customer/country identifiers, remove cancelled
invoices (invoice numbers beginning with C), retain non-cancelled return lines
(negative quantity) so revenue is net of returns, and exclude rows without a
usable customer/date/price/quantity for customer analytics.
"""
from pathlib import Path
import re
import numpy as np
import pandas as pd
import json

DATA_DIR = Path(__file__).resolve().parents[1] / "data"
WORKBOOK = DATA_DIR / "online_retail_II.xlsx"
CACHE = DATA_DIR / "uci_online_retail_ii_normalized.csv"
REPORT_FILE = DATA_DIR / "uci_online_retail_ii_report.json"
DATASET_NAME = "UCI Online Retail II"
_LOAD_REPORT = {}

_CATEGORY_RULES = [
    ("Shipping & Postage", ("POSTAGE", "CARRIAGE", "DOTCOM", "PACKAGING")),
    ("Jewellery & Accessories", ("NECKLACE", "BRACELET", "EARRING", "JEWEL", "RING", "CHARM", "BROOCH", "WATCH", "HAIRCLIP")),
    ("Clothing & Bags", ("BAG", "SCARF", "HAT", "APRON", "GLOVE", "PURSE", "UMBRELLA", "SOCK", "SHIRT", "DRESS")),
    ("Toys & Games", ("TOY", "GAME", "PUZZLE", "DOLL", "BLOCK", "TEDDY", "BEAR", "CHILD", "KIDS", "ROBOT")),
    ("Stationery & Crafts", ("PAPER", "CRAFT", "CARD", "NOTEBOOK", "PEN", "PENCIL", "STICKER", "ENVELOPE", "STAMP", "WRAP", "RIBBON", "SCRAPBOOK", "POSTCARD")),
    ("Garden & Outdoor", ("GARDEN", "BIRD", "PLANT", "FLOWER", "SEED", "WATERING", "OUTDOOR", "PICNIC")),
    ("Gifts & Seasonal", ("CHRISTMAS", "XMAS", "EASTER", "HALLOWEEN", "VALENTINE", "GIFT", "SANTA", "JINGLE", "SEASONAL", "PARTY")),
    ("Home & Kitchen", ("KITCHEN", "MUG", "CUP", "PLATE", "BOWL", "GLASS", "JUG", "CANDLE", "LIGHT", "LANTERN", "FRAME", "TIN", "CUSHION", "CLOCK", "HOLDER", "TEA TOWEL", "CUTLERY", "CAKE", "BUNTING", "DECORATION", "HANGER", "STORAGE", "BASKET", "MIRROR", "COASTER", "VASE", "TRAY", "SOAP", "BATHROOM", "HEART")),
]


def infer_product_category(product_name: str) -> str:
    description = str(product_name or "").upper()
    for category, keywords in _CATEGORY_RULES:
        if any(re.search(rf"\b{re.escape(keyword)}\b", description) for keyword in keywords):
            return category
    return "Other"


def _fill_missing_categories(frame: pd.DataFrame) -> pd.DataFrame:
    frame = frame.copy()
    if "category" not in frame.columns:
        frame["category"] = pd.NA
    category = frame["category"].fillna("").astype(str).str.strip()
    missing = category.str.casefold().isin({"", "unclassified", "not provided"})
    if missing.any():
        missing_names = frame.loc[missing, "product_name"]
        unique_names = missing_names.drop_duplicates()
        inferred_by_name = dict(zip(unique_names, unique_names.map(infer_product_category)))
        category.loc[missing] = missing_names.map(inferred_by_name)
    frame["category"] = category
    return frame


def _clean_customer_id(series):
    values = series.astype("string").str.strip()
    numeric = pd.to_numeric(values, errors="coerce")
    whole_numbers = numeric.notna() & (numeric % 1 == 0)
    values.loc[whole_numbers] = numeric.loc[whole_numbers].astype("Int64").astype("string")
    return values.mask(values.str.casefold().isin({"", "nan", "<na>", "none"}), pd.NA)


def _clean_headers(frame: pd.DataFrame) -> pd.DataFrame:
    frame = frame.copy()
    frame.columns = [
        re.sub(r"_+", "_", re.sub(r"[^a-z0-9]+", "_", str(column).strip().lower())).strip("_")
        for column in frame.columns
    ]
    return frame


def normalize_olist_tables(frames: list[tuple[str, pd.DataFrame]]) -> pd.DataFrame | None:
    tables = {}
    found_olist_table = False
    for filename, raw_frame in frames:
        frame = _clean_headers(raw_frame)
        name = Path(filename).stem.lower()
        if "order_items" in name or {"order_id", "order_item_id", "product_id", "price"}.issubset(frame.columns):
            tables["items"] = frame
            found_olist_table = True
        elif ("orders_dataset" in name or "order_dataset" in name) or {
            "order_id", "customer_id", "order_purchase_timestamp",
        }.issubset(frame.columns):
            tables["orders"] = frame
            found_olist_table = True
        elif "customers_dataset" in name or {"customer_id", "customer_unique_id", "customer_state"}.issubset(frame.columns):
            tables["customers"] = frame
        elif "products_dataset" in name or {"product_id", "product_category_name"}.issubset(frame.columns):
            tables["products"] = frame
        elif "product_category_name_translation" in name or {
            "product_category_name", "product_category_name_english",
        }.issubset(frame.columns):
            tables["translations"] = frame

    if not found_olist_table:
        return None
    if "orders" not in tables or "items" not in tables:
        raise ValueError("Olist data needs both olist_orders_dataset.csv and olist_order_items_dataset.csv.")

    orders = tables["orders"]
    items = tables["items"]
    order_columns = ["order_id", "customer_id", "order_purchase_timestamp"]
    if "order_status" in orders.columns:
        orders = orders[~orders.order_status.astype("string").str.casefold().isin({"canceled", "cancelled", "unavailable"})]
        order_columns.append("order_status")
    base = items.merge(orders[order_columns].drop_duplicates("order_id"), on="order_id", how="inner")
    base = base.rename(columns={"order_purchase_timestamp": "order_date", "price": "unit_price"})
    base["quantity"] = 1
    base["product_name"] = base["product_id"].map(lambda value: f"Product {str(value)[:10]}")
    base["region"] = "Unknown"
    base["city"] = "Unknown"

    if "customers" in tables:
        customer_columns = ["customer_id", "customer_unique_id"]
        if "customer_state" in tables["customers"].columns:
            customer_columns.append("customer_state")
        if "customer_city" in tables["customers"].columns:
            customer_columns.append("customer_city")
        customers = tables["customers"][customer_columns].drop_duplicates("customer_id")
        base = base.merge(customers, on="customer_id", how="left")
        base["customer_id"] = base["customer_unique_id"].fillna(base["customer_id"])
        if "customer_state" in base.columns:
            base["region"] = base["customer_state"].fillna("Unknown")
        if "customer_city" in base.columns:
            base["city"] = base["customer_city"].fillna("Unknown")

    if "products" in tables:
        products = tables["products"][["product_id", "product_category_name"]].drop_duplicates("product_id")
        if "translations" in tables:
            translations = tables["translations"][["product_category_name", "product_category_name_english"]]
            translations = translations.drop_duplicates("product_category_name")
            products = products.merge(translations, on="product_category_name", how="left")
            products["category"] = products["product_category_name_english"].fillna(products["product_category_name"])
        else:
            products["category"] = products["product_category_name"]
        products["category"] = (
            products["category"].fillna("").astype(str).str.replace("_", " ", regex=False)
            .str.replace(r"\s+", " ", regex=True).str.strip().str.title()
        )
        base = base.merge(products[["product_id", "category"]], on="product_id", how="left")

    return normalize(base, source_sheet="Olist e-commerce bundle")


def normalize(df: pd.DataFrame, source_sheet: str = "Uploaded file") -> pd.DataFrame:
    df = _clean_headers(df)
    aliases = {
        "invoicedate": "order_date", "invoice_date": "order_date",
        "invoice": "order_id", "stockcode": "product_id",
        "description": "product_name", "customerid": "customer_id",
        "country": "region", "price": "unit_price", "unitprice": "unit_price",
        "invoiceno": "order_id", "transaction_id": "order_id", "order_number": "order_id",
        "date": "order_date", "date_of_purchase": "order_date", "transaction_date": "order_date",
        "order_purchase_timestamp": "order_date", "created_at": "order_date",
        "customer_unique_id": "customer_id", "client_id": "customer_id", "buyer_id": "customer_id",
        "user_id": "customer_id", "customer": "customer_id",
        "sku": "product_id", "item_id": "product_id", "product_code": "product_id",
        "item_name": "product_name", "product_title": "product_name",
        "qty": "quantity", "units": "quantity", "unitprice": "unit_price",
        "item_price": "unit_price", "sale_price": "unit_price",
        "sales_amount": "line_revenue", "revenue": "line_revenue",
        "sales": "line_revenue", "amount": "line_revenue",
        "total_sales": "line_revenue", "total_revenue": "line_revenue",
        "transaction_amount": "line_revenue", "order_total": "line_revenue",
        "payment_value": "line_revenue",
        "state": "region", "customer_state": "region", "customer_country": "region",
        "customer_city": "city", "town": "city",
    }
    for alias, target in aliases.items():
        if alias in df.columns and target not in df.columns:
            df = df.rename(columns={alias: target})

    if "order_date" not in df.columns:
        raise ValueError("Missing a sales date column. Expected order_date, invoice_date, date, or transaction_date.")
    if "quantity" not in df.columns:
        df["quantity"] = 1
    if "unit_price" not in df.columns:
        if "line_revenue" in df.columns:
            quantities = pd.to_numeric(df["quantity"], errors="coerce").replace(0, np.nan)
            amounts = pd.to_numeric(df["line_revenue"], errors="coerce")
            df["unit_price"] = amounts / quantities
        else:
            raise ValueError("Missing a sales amount column. Expected unit_price, price, or a line revenue/amount column.")
    if "product_name" not in df.columns and "product_id" not in df.columns:
        raise ValueError("Missing a product column. Include a product name, description, SKU, or product ID.")
    if "product_id" not in df.columns:
        df["product_id"] = df["product_name"]
    if "product_name" not in df.columns:
        df["product_name"] = df["product_id"].map(lambda value: f"Product {str(value)[:10]}")
    if "customer_id" not in df.columns:
        df["customer_id"] = "Unknown"
    if "region" not in df.columns:
        df["region"] = "Unknown"
    if "city" not in df.columns:
        df["city"] = "Unknown"

    if "order_id" not in df.columns:
        df["order_id"] = [f"UPLOAD-{i:09d}" for i in range(len(df))]
    if "source_sheet" not in df.columns:
        df["source_sheet"] = source_sheet

    df["order_id"] = df["order_id"].astype("string").str.strip()
    df["customer_id"] = _clean_customer_id(df["customer_id"])
    df["product_id"] = df["product_id"].astype("string").str.strip()
    df["product_name"] = df["product_name"].fillna("Unknown product").astype(str).str.strip()
    df = _fill_missing_categories(df)
    df["region"] = df["region"].fillna("Unknown").astype(str).str.strip()
    df["city"] = df["city"].fillna("Unknown").astype(str).str.strip()
    df["order_date"] = pd.to_datetime(df["order_date"], errors="coerce", dayfirst=False)
    df["quantity"] = pd.to_numeric(df["quantity"], errors="coerce")
    df["unit_price"] = pd.to_numeric(df["unit_price"], errors="coerce")

    invoice_cancelled = df["order_id"].str.upper().str.startswith("C", na=False)
    valid = (
        df["order_date"].notna()
        & df["customer_id"].notna()
        & df["order_id"].notna()
        & df["product_id"].notna()
        & df["quantity"].notna()
        & (df["quantity"] != 0)
        & df["unit_price"].notna()
        & (df["unit_price"] > 0)
        & ~invoice_cancelled
    )
    report = {
        "source_rows": int(len(df)),
        "cancelled_invoice_rows_excluded": int(invoice_cancelled.sum()),
        "invalid_or_unusable_rows_excluded": int((~valid & ~invoice_cancelled).sum()),
        "return_rows_retained": int((valid & (df["quantity"] < 0)).sum()),
    }
    out = df.loc[valid, ["order_id", "order_date", "customer_id", "product_id", "product_name", "category", "quantity", "unit_price", "region", "city", "source_sheet"]].copy()
    out["revenue"] = out["quantity"] * out["unit_price"]
    out["is_return"] = out["quantity"] < 0
    out["unit_cost"] = np.nan  # Not supplied by UCI Online Retail II.
    _LOAD_REPORT.update(report)
    return out.reset_index(drop=True)


def load_workbook() -> pd.DataFrame:
    if not WORKBOOK.exists():
        raise FileNotFoundError(
            f"Dataset workbook not found: {WORKBOOK}. Place online_retail_II.xlsx in backend/data/."
        )
    sheets = pd.read_excel(WORKBOOK, sheet_name=None, engine="openpyxl")
    frames = []
    sheet_reports = []
    for sheet_name, frame in sheets.items():
        normalized = normalize(frame, source_sheet=sheet_name)
        frames.append(normalized)
        sheet_reports.append(dict(_LOAD_REPORT))
    result = pd.concat(frames, ignore_index=True)
    # Cache normalized records so later application starts avoid parsing the workbook again.
    result.to_csv(CACHE, index=False)
    _LOAD_REPORT.clear()
    _LOAD_REPORT.update({
        "source_rows": sum(r.get("source_rows", 0) for r in sheet_reports),
        "cancelled_invoice_rows_excluded": sum(r.get("cancelled_invoice_rows_excluded", 0) for r in sheet_reports),
        "invalid_or_unusable_rows_excluded": sum(r.get("invalid_or_unusable_rows_excluded", 0) for r in sheet_reports),
        "returns_retained": sum(r.get("return_rows_retained", 0) for r in sheet_reports),
        "source_sheets": list(sheets.keys()), "dataset_name": DATASET_NAME,
        "source_file": WORKBOOK.name, "loaded_rows": int(len(result)),
        "currency": "GBP", "loaded_from_cache": False,
    })
    REPORT_FILE.write_text(json.dumps(_LOAD_REPORT, indent=2), encoding="utf-8")
    return result


def load_sales() -> pd.DataFrame:
    if CACHE.exists():
        df = pd.read_csv(CACHE, parse_dates=["order_date"], dtype={"order_id": "string", "customer_id": "string", "product_id": "string"})
        df = _fill_missing_categories(df)
        if "city" not in df.columns:
            df["city"] = "Unknown"
        if REPORT_FILE.exists():
            _LOAD_REPORT.update(json.loads(REPORT_FILE.read_text(encoding="utf-8")))
        _LOAD_REPORT.update({
            "dataset_name": DATASET_NAME, "source_file": WORKBOOK.name,
            "source_sheets": ["Year 2009-2010", "Year 2010-2011"],
            "loaded_rows": int(len(df)), "currency": "GBP", "loaded_from_cache": True,
        })
        return df
    return load_workbook()


def dataset_info(df: pd.DataFrame) -> dict:
    return {
        **_LOAD_REPORT,
        "dataset_name": _LOAD_REPORT.get("dataset_name", DATASET_NAME),
        "loaded_rows": int(len(df)),
        "customers": int(df.customer_id.nunique()),
        "products": int(df.product_id.nunique()),
        "countries": int(df.region.nunique()),
        "date_min": str(df.order_date.min().date()),
        "date_max": str(df.order_date.max().date()),
        "returns_retained": int(df.is_return.sum()) if "is_return" in df else int((df.quantity < 0).sum()),
        "currency": "GBP",
        "category_available": False,
        "unit_cost_available": False,
    }
