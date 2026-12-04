"""DuckDB storage and query helpers for the bundled normalized sales dataset."""

from pathlib import Path
from threading import RLock

import duckdb
import pandas as pd

from .data import DATA_DIR, infer_product_category

DATABASE_PATH = DATA_DIR / "sales_intelligence.duckdb"
CSV_PATH = DATA_DIR / "uci_online_retail_ii_normalized.csv"
TABLE_NAME = "sales_transactions"
METADATA_TABLE = "app_metadata"
CATEGORY_MIGRATION_KEY = "category_inference_v1"
_INITIALIZATION_LOCK = RLock()

_CSV_TYPES = """{
    'order_id': 'VARCHAR',
    'order_date': 'TIMESTAMP',
    'customer_id': 'VARCHAR',
    'product_id': 'VARCHAR',
    'product_name': 'VARCHAR',
    'category': 'VARCHAR',
    'quantity': 'DOUBLE',
    'unit_price': 'DOUBLE',
    'region': 'VARCHAR',
    'source_sheet': 'VARCHAR',
    'revenue': 'DOUBLE',
    'is_return': 'BOOLEAN',
    'unit_cost': 'DOUBLE'
}"""

_REQUIRED_COLUMNS = {
    "order_id",
    "order_date",
    "customer_id",
    "product_id",
    "product_name",
    "category",
    "quantity",
    "unit_price",
    "region",
    "city",
    "source_sheet",
    "revenue",
    "is_return",
    "unit_cost",
}


class DuckDBService:
    def __init__(self, database_path: Path = DATABASE_PATH, csv_path: Path = CSV_PATH):
        self.database_path = Path(database_path)
        self.csv_path = Path(csv_path)
        self._initialized = False
        self._row_count = 0

    def _connect(self, read_only=False):
        return duckdb.connect(str(self.database_path), read_only=read_only)

    def query_df(self, sql: str, parameters=()) -> pd.DataFrame:
        self.ensure_initialized()
        connection = self._connect(read_only=True)
        try:
            return connection.execute(sql, parameters).fetchdf()
        finally:
            connection.close()

    def execute(self, sql: str, parameters=()):
        self.ensure_initialized()
        connection = self._connect(read_only=True)
        try:
            return connection.execute(sql, parameters).fetchall()
        finally:
            connection.close()

    def _validate_table(self, connection) -> int:
        columns = {
            row[0].lower()
            for row in connection.execute(f"DESCRIBE {TABLE_NAME}").fetchall()
        }
        missing = _REQUIRED_COLUMNS - columns
        if missing:
            raise RuntimeError(
                f"DuckDB table {TABLE_NAME} is missing required columns: "
                f"{', '.join(sorted(missing))}."
            )
        row = connection.execute(
            f"""
            SELECT COUNT(*),
                   COUNT(*) FILTER (WHERE order_date IS NULL),
                   COUNT(*) FILTER (WHERE quantity IS NULL OR unit_price IS NULL OR revenue IS NULL),
                   COUNT(*) FILTER (WHERE customer_id IS NULL OR TRIM(customer_id) = ''),
                   COUNT(*) FILTER (WHERE UPPER(order_id) LIKE 'C%')
            FROM {TABLE_NAME}
            """
        ).fetchone()
        row_count, invalid_dates, invalid_amounts, missing_customers, cancelled = row
        if row_count == 0:
            raise RuntimeError(f"DuckDB table {TABLE_NAME} contains no sales rows.")
        if invalid_dates or invalid_amounts or missing_customers or cancelled:
            raise RuntimeError(
                "DuckDB sales data failed validation "
                f"(invalid dates: {invalid_dates}, invalid amounts: {invalid_amounts}, "
                f"missing customer IDs: {missing_customers}, cancelled invoices: {cancelled})."
            )
        return int(row_count)

    def ensure_initialized(self) -> int:
        with _INITIALIZATION_LOCK:
            if self._initialized:
                return self._row_count
            self.database_path.parent.mkdir(parents=True, exist_ok=True)
            connection = self._connect()
            try:
                connection.create_function(
                    "infer_product_category",
                    infer_product_category,
                    [duckdb.sqltypes.VARCHAR],
                    duckdb.sqltypes.VARCHAR,
                    null_handling="special",
                )
                tables = {
                    row[0]
                    for row in connection.execute("SHOW TABLES").fetchall()
                }
                if TABLE_NAME not in tables:
                    if not self.csv_path.is_file():
                        raise FileNotFoundError(
                            f"Normalized sales CSV not found: {self.csv_path}"
                        )
                    connection.execute(
                        f"""
                        CREATE TABLE {TABLE_NAME} AS
                        SELECT
                            TRIM(order_id) AS order_id,
                            CAST(order_date AS TIMESTAMP) AS order_date,
                            NULLIF(TRIM(customer_id), '') AS customer_id,
                            TRIM(product_id) AS product_id,
                            COALESCE(NULLIF(TRIM(product_name), ''), 'Unknown product') AS product_name,
                            CASE
                                WHEN category IS NULL OR LOWER(TRIM(category)) IN ('', 'unclassified', 'not provided')
                                THEN infer_product_category(product_name)
                                ELSE TRIM(category)
                            END AS category,
                            CAST(quantity AS DOUBLE) AS quantity,
                            CAST(unit_price AS DOUBLE) AS unit_price,
                            COALESCE(NULLIF(TRIM(region), ''), 'Unknown') AS region,
                            'Unknown' AS city,
                            COALESCE(NULLIF(TRIM(source_sheet), ''), 'UCI Online Retail II') AS source_sheet,
                            CAST(revenue AS DOUBLE) AS revenue,
                            CAST(is_return AS BOOLEAN) AS is_return,
                            CAST(unit_cost AS DOUBLE) AS unit_cost
                        FROM read_csv_auto(?, header = true, types = {_CSV_TYPES})
                        WHERE order_id IS NOT NULL
                          AND NOT (UPPER(TRIM(order_id)) LIKE 'C%')
                          AND order_date IS NOT NULL
                          AND customer_id IS NOT NULL
                          AND TRIM(customer_id) <> ''
                          AND product_id IS NOT NULL
                          AND quantity IS NOT NULL
                          AND quantity != 0
                          AND unit_price IS NOT NULL
                          AND unit_price > 0
                          AND revenue IS NOT NULL
                        """,
                        [str(self.csv_path)],
                    )
                connection.execute(
                    f"CREATE TABLE IF NOT EXISTS {METADATA_TABLE} (key VARCHAR PRIMARY KEY, value VARCHAR NOT NULL)"
                )
                migration = connection.execute(
                    f"SELECT value FROM {METADATA_TABLE} WHERE key = ?",
                    [CATEGORY_MIGRATION_KEY],
                ).fetchone()
                if migration is None:
                    connection.execute(
                        f"""
                        UPDATE {TABLE_NAME}
                        SET category = infer_product_category(product_name)
                        WHERE category IS NULL
                           OR LOWER(TRIM(category)) IN ('', 'unclassified', 'not provided')
                        """
                    )
                    connection.execute(
                        f"INSERT INTO {METADATA_TABLE} VALUES (?, ?)",
                        [CATEGORY_MIGRATION_KEY, "completed"],
                    )
                self._row_count = self._validate_table(connection)
                self._initialized = True
                return self._row_count
            finally:
                connection.close()

    def status(self) -> dict:
        rows = self.ensure_initialized()
        return {
            "connected": True,
            "database": self.database_path.name,
            "path": str(self.database_path),
            "table": TABLE_NAME,
            "rows": rows,
        }

    def dataset_info(self) -> dict:
        stats = self.execute(
            f"""
            SELECT COUNT(*) AS loaded_rows,
                   COUNT(DISTINCT customer_id) AS customers,
                   COUNT(DISTINCT product_id) AS products,
                   COUNT(DISTINCT region) AS countries,
                   MIN(order_date) AS date_min,
                   MAX(order_date) AS date_max,
                   COUNT(*) FILTER (WHERE quantity < 0) AS returns_retained
            FROM {TABLE_NAME}
            """
        )[0]
        date_min = pd.Timestamp(stats[4]).date() if stats[4] else None
        date_max = pd.Timestamp(stats[5]).date() if stats[5] else None
        return {
            "dataset_name": "UCI Online Retail II",
            "source_file": self.csv_path.name,
            "loaded_rows": int(stats[0]),
            "customers": int(stats[1]),
            "products": int(stats[2]),
            "countries": int(stats[3]),
            "date_min": str(date_min) if date_min else None,
            "date_max": str(date_max) if date_max else None,
            "returns_retained": int(stats[6]),
            "currency": "GBP",
            "category_available": False,
            "unit_cost_available": False,
            "database": self.database_path.name,
            "database_path": str(self.database_path),
            "table": TABLE_NAME,
        }

    def sales(self, where_sql="", parameters=()) -> pd.DataFrame:
        where = f" WHERE {where_sql}" if where_sql else ""
        return self.query_df(
            f"SELECT * FROM {TABLE_NAME}{where} ORDER BY order_date, order_id",
            parameters,
        )


duckdb_service = DuckDBService()
