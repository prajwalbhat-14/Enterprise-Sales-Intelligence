from threading import RLock
from time import monotonic

import pandas as pd

from .config import SNOWFLAKE_CONFIG

_CACHE_TTL_SECONDS = 300
_cache_lock = RLock()
_cached_sales: pd.DataFrame | None = None
_cache_loaded_at = 0.0


def get_connection():
    if not SNOWFLAKE_CONFIG or not all(
        key in SNOWFLAKE_CONFIG for key in ("account", "user", "password")
    ):
        raise RuntimeError(
            "Snowflake is not configured. Add credentials to backend/.env."
        )
    import snowflake.connector

    return snowflake.connector.connect(**SNOWFLAKE_CONFIG)


def test_connection():
    conn = get_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute(
                "SELECT CURRENT_VERSION(), CURRENT_DATABASE(), CURRENT_WAREHOUSE()"
            )
            row = cursor.fetchone()
        return {
            "connected": True,
            "version": row[0],
            "database": row[1],
            "warehouse": row[2],
        }
    finally:
        conn.close()


def load_sales_from_snowflake(force_refresh: bool = False) -> pd.DataFrame:
    global _cached_sales, _cache_loaded_at

    with _cache_lock:
        if force_refresh:
            _cached_sales = None
            _cache_loaded_at = 0.0
        if (
            _cached_sales is not None
            and monotonic() - _cache_loaded_at < _CACHE_TTL_SECONDS
        ):
            return _cached_sales

        conn = get_connection()
        try:
            with conn.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT ORDER_ID, ORDER_DATE, CUSTOMER_ID, PRODUCT_ID,
                           PRODUCT_NAME, CATEGORY, QUANTITY, UNIT_PRICE, REGION,
                           SOURCE_SHEET, REVENUE, IS_RETURN, UNIT_COST
                    FROM SALES_INTELLIGENCE.RAW.SALES_TRANSACTIONS
                    WHERE ORDER_DATE IS NOT NULL
                    """
                )
                sales = cursor.fetch_pandas_all()
        finally:
            conn.close()

        if sales is None or sales.empty:
            raise RuntimeError(
                "Snowflake returned no sales rows. Load data into "
                "SALES_INTELLIGENCE.RAW.SALES_TRANSACTIONS first."
            )

        sales.columns = [column.lower() for column in sales.columns]
        sales["order_date"] = pd.to_datetime(sales["order_date"], errors="coerce")
        sales["quantity"] = pd.to_numeric(sales["quantity"], errors="coerce").fillna(0)
        sales["unit_price"] = pd.to_numeric(sales["unit_price"], errors="coerce")
        sales["revenue"] = pd.to_numeric(sales["revenue"], errors="coerce")
        sales["revenue"] = sales["revenue"].fillna(
            sales["quantity"] * sales["unit_price"]
        )
        for column in ("order_id", "customer_id", "product_id"):
            sales[column] = sales[column].astype("string")
        for column in ("product_name", "region"):
            sales[column] = sales[column].fillna("Unknown").astype(str)
        sales["category"] = sales["category"].fillna("Unclassified").astype(str)
        sales["city"] = "Unknown"
        sales["is_return"] = sales["is_return"].fillna(
            sales["quantity"] < 0
        ).astype(bool)

        sales = sales.dropna(subset=["order_date"]).reset_index(drop=True)
        _cached_sales = sales
        _cache_loaded_at = monotonic()
        return _cached_sales
