from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from io import BytesIO
from threading import Barrier
import sys
import time
from types import SimpleNamespace
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi.testclient import TestClient

from app import main as main_module
from app import data as data_module
from app.main import app
from app.data import normalize


def test_missing_categories_are_inferred_once_per_unique_product(monkeypatch):
    import pandas as pd

    frame = pd.DataFrame({
        "product_name": ["Desk lamp", "Desk lamp", "Puzzle", "Puzzle"],
        "category": ["", None, "Provided", "unclassified"],
    })
    inferred_names = []

    def infer(name):
        inferred_names.append(name)
        return f"Category: {name}"

    monkeypatch.setattr(data_module, "infer_product_category", infer)

    result = data_module._fill_missing_categories(frame)

    assert inferred_names == ["Desk lamp", "Puzzle"]
    assert result.category.tolist() == [
        "Category: Desk lamp",
        "Category: Desk lamp",
        "Provided",
        "Category: Puzzle",
    ]


def test_categories_already_present_skip_inference(monkeypatch):
    import pandas as pd

    def fail_if_inferred(_name):
        raise AssertionError("Existing categories must not be re-inferred.")

    monkeypatch.setattr(data_module, "infer_product_category", fail_if_inferred)

    result = data_module._fill_missing_categories(pd.DataFrame({
        "product_name": ["Desk lamp"],
        "category": ["Supplied category"],
    }))

    assert result.category.tolist() == ["Supplied category"]


def test_normalize_infers_missing_product_categories():
    import pandas as pd

    frame = pd.DataFrame({
        "Invoice": ["1001", "1002", "1003"],
        "StockCode": ["P1", "P2", "P3"],
        "Description": ["WHITE HANGING HEART T-LIGHT HOLDER", "JUMBO BAG RED RETROSPOT", "POSTAGE"],
        "Quantity": [1, 1, 1],
        "InvoiceDate": ["2024-01-15", "2024-01-16", "2024-01-17"],
        "Price": [10, 12, 2],
        "Customer ID": [101, 102, 103],
        "Country": ["United Kingdom", "France", "Germany"],
    })

    result = normalize(frame)

    assert result.category.tolist() == [
        "Home & Kitchen",
        "Clothing & Bags",
        "Shipping & Postage",
    ]


def test_normalize_preserves_text_customer_ids_and_common_sales_aliases():
    import pandas as pd

    frame = pd.DataFrame({
        "InvoiceNo": ["A-1"],
        "SKU": ["SKU-1"],
        "Item Name": ["Desk Lamp"],
        "Units": [2],
        "Transaction Date": ["2024-01-15"],
        "Sales Amount": [15],
        "Customer": ["customer-west-1"],
        "State": ["CA"],
        "City": ["Sacramento"],
    })

    result = normalize(frame)

    assert result.iloc[0].customer_id == "customer-west-1"
    assert result.iloc[0].order_id == "A-1"
    assert result.iloc[0].region == "CA"
    assert result.iloc[0].city == "Sacramento"
    assert result.iloc[0].revenue == 15


def test_health_uses_bundled_dataset():
    with TestClient(app) as client:
        response = client.get("/api/health")

    assert response.status_code == 200
    result = response.json()
    assert result["status"] == "healthy"
    assert result["rows"] > 0
    assert result["dataset"] == "UCI Online Retail II"


def test_ready_does_not_load_the_sales_dataset(monkeypatch):
    def fail_if_loaded():
        raise AssertionError("Readiness must not load sales data.")

    monkeypatch.setattr(main_module, "load_sales", fail_if_loaded)

    with TestClient(app) as client:
        response = client.get("/api/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ready"}


def test_local_sales_loads_once_for_concurrent_requests(monkeypatch):
    barrier = Barrier(8)
    calls = []
    sales = object()

    def load_once():
        calls.append(True)
        time.sleep(0.05)
        return sales

    monkeypatch.setattr(main_module, "df", None)
    monkeypatch.setattr(main_module, "load_sales", load_once)

    def request_sales():
        barrier.wait()
        return main_module.local_sales()

    with ThreadPoolExecutor(max_workers=8) as executor:
        results = list(executor.map(lambda _: request_sales(), range(8)))

    assert results == [sales] * 8
    assert len(calls) == 1


def test_unfiltered_dataframe_is_not_copied(monkeypatch):
    import pandas as pd

    sales = pd.DataFrame({"order_id": ["1"]})
    monkeypatch.setattr(main_module, "source_dataframe", lambda _source: sales)

    assert main_module.filtered() is sales


def test_overview_returns_dataset_metrics():
    with TestClient(app) as client:
        response = client.get("/api/overview")

    assert response.status_code == 200
    result = response.json()
    assert result["revenue"] > 0
    assert result["orders"] > 0
    assert result["customers"] > 0
    assert result["currency"] == "GBP"


def test_duckdb_source_uses_initialized_database_for_dashboard_analytics():
    with TestClient(app) as client:
        health = client.get("/api/health", params={"source": "duckdb"})
        info = client.get("/api/dataset-info", params={"source": "duckdb"})
        local_overview = client.get("/api/overview", params={"source": "local"}).json()
        overview = client.get("/api/overview", params={"source": "duckdb"}).json()
        local_filters = client.get("/api/filters", params={"source": "local"}).json()
        trend = client.get("/api/revenue-trend", params={"source": "duckdb"}).json()
        quarterly_trend = client.get(
            "/api/revenue-trend",
            params={"source": "duckdb", "grain": "quarter"},
        ).json()
        weekly_trend = client.get(
            "/api/revenue-trend",
            params={"source": "duckdb", "grain": "week"},
        ).json()
        products = client.get("/api/products", params={"source": "duckdb", "limit": 5}).json()
        local_products = client.get("/api/products", params={"source": "local", "limit": 5}).json()
        regions = client.get("/api/regions", params={"source": "duckdb"}).json()
        categories = client.get("/api/categories", params={"source": "duckdb"}).json()
        segments = client.get("/api/segments", params={"source": "duckdb"}).json()
        customers = client.get("/api/rfm", params={"source": "duckdb", "limit": 5}).json()
        forecast = client.get("/api/forecast", params={"source": "duckdb"}).json()
        forecast_comparison = client.get(
            "/api/forecast-comparison",
            params={"source": "duckdb", "horizon": 2},
        ).json()
        filtered = client.get(
            "/api/overview",
            params={"source": "duckdb", "region": "United Kingdom", "start": "2010-01-01", "end": "2010-01-31"},
        ).json()
        filters = client.get("/api/filters", params={"source": "duckdb"}).json()

    assert health.status_code == 200
    assert health.json()["connected"] is True
    assert health.json()["database"] == "sales_intelligence.duckdb"
    assert health.json()["rows"] == info.json()["loaded_rows"]
    assert info.json()["source_file"] == "uci_online_retail_ii_normalized.csv"
    assert filters["categories"] == local_filters["categories"]
    assert overview["revenue"] == local_overview["revenue"]
    assert overview["orders"] == local_overview["orders"]
    assert overview["customers"] == local_overview["customers"]
    assert overview["average_order_value"] == local_overview["average_order_value"]
    assert trend and abs(sum(row["revenue"] for row in trend) - overview["revenue"]) <= 0.02
    assert quarterly_trend and abs(sum(row["revenue"] for row in quarterly_trend) - overview["revenue"]) <= 0.02
    assert weekly_trend and abs(sum(row["revenue"] for row in weekly_trend) - overview["revenue"]) <= 0.02
    assert products and sum(row["revenue"] for row in products) <= overview["revenue"]
    assert products == local_products
    assert all(product["category"].casefold() != "unclassified" for product in products)
    assert regions and abs(sum(row["revenue"] for row in regions) - overview["revenue"]) <= 0.02
    assert categories and abs(sum(row["revenue"] for row in categories) - overview["revenue"]) <= 0.02
    assert segments and abs(sum(row["revenue"] for row in segments) - overview["revenue"]) <= 0.02
    assert customers and all(row["frequency"] > 0 for row in customers)
    assert len(forecast) == 6
    assert forecast_comparison["frequency"] == "month"
    assert len(forecast_comparison["forecast"]) == 2
    assert filtered["revenue"] > 0
    assert filters["source"] == "duckdb"
    assert filters["dataset_name"] == "UCI Online Retail II"


def test_revenue_trend_returns_monthly_results():
    with TestClient(app) as client:
        response = client.get("/api/revenue-trend")

    assert response.status_code == 200
    result = response.json()
    assert result
    assert all(item["period"] and item["revenue"] >= 0 for item in result)


def test_csv_upload_refreshes_all_analysis_endpoints():
    csv_data = (
        "Invoice,StockCode,Description,Quantity,InvoiceDate,Price,Customer ID,Country\n"
        "1001,P1,WHITE HANGING HEART T-LIGHT HOLDER,2,2024-01-15,10,101,United Kingdom\n"
        "1002,P2,JUMBO BAG RED RETROSPOT,3,2024-02-15,12,102,France\n"
        "1003,P1,WHITE HANGING HEART T-LIGHT HOLDER,4,2024-03-15,10,103,United Kingdom\n"
        "1004,P3,PAPER CRAFT CARD,1,2024-04-15,20,104,Germany\n"
        "1005,P2,JUMBO BAG RED RETROSPOT,5,2024-05-15,12,105,France\n"
    ).encode()

    with TestClient(app) as client:
        uploaded = client.post(
            "/api/upload",
            files={"file": ("sample_sales.csv", csv_data, "text/csv")},
        )
        assert uploaded.status_code == 200
        assert uploaded.json()["rows"] == 5

        responses = {
            "health": client.get("/api/health"),
            "overview": client.get("/api/overview"),
            "trend": client.get("/api/revenue-trend"),
            "products": client.get("/api/products"),
            "regions": client.get("/api/regions"),
            "segments": client.get("/api/segments"),
            "customers": client.get("/api/rfm"),
            "forecast": client.get("/api/forecast"),
            "forecast_comparison": client.get("/api/forecast-comparison"),
            "filters": client.get("/api/filters"),
            "weekly_filters": client.get("/api/filters", params={"grain": "week"}),
            "quarterly_filters": client.get("/api/filters", params={"grain": "quarter"}),
            "period_overview": client.get("/api/overview", params={"start": "2024-01-01", "end": "2024-03-31"}),
            "period_trend": client.get("/api/revenue-trend", params={"start": "2024-01-01", "end": "2024-03-31"}),
            "period_products": client.get("/api/products", params={"start": "2024-01-01", "end": "2024-03-31"}),
            "period_regions": client.get("/api/regions", params={"start": "2024-01-01", "end": "2024-03-31"}),
            "period_categories": client.get("/api/categories", params={"start": "2024-01-01", "end": "2024-03-31"}),
            "period_segments": client.get("/api/segments", params={"start": "2024-01-01", "end": "2024-03-31"}),
            "period_customers": client.get("/api/rfm", params={"start": "2024-01-01", "end": "2024-03-31"}),
            "quarter": client.get("/api/overview", params={"quarter": "2024-Q1", "region": "United Kingdom"}),
            "quarter_trend": client.get("/api/revenue-trend", params={"quarter": "2024-Q1", "region": "United Kingdom", "grain": "quarter"}),
            "quarter_regions": client.get("/api/regions", params={"quarter": "2024-Q1", "region": "United Kingdom"}),
            "quarter_segments": client.get("/api/segments", params={"quarter": "2024-Q1", "region": "United Kingdom"}),
            "quarter_customers": client.get("/api/rfm", params={"quarter": "2024-Q1", "region": "United Kingdom"}),
            "selected_quarter_forecast": client.get("/api/forecast", params={"quarter": "2024-Q2"}),
            "all_quarters_forecast": client.get("/api/forecast", params={"quarter": "All"}),
            "weekly_trend": client.get("/api/revenue-trend", params={"grain": "week"}),
            "quarterly_trend": client.get("/api/revenue-trend", params={"grain": "quarter"}),
            "weekly_forecast": client.get("/api/forecast", params={"grain": "week"}),
            "quarterly_forecast": client.get("/api/forecast", params={"grain": "quarter"}),
            "category_overview": client.get("/api/overview", params={"category": "Clothing & Bags"}),
            "category_trend": client.get("/api/revenue-trend", params={"category": "Clothing & Bags"}),
            "category_products": client.get("/api/products", params={"category": "Clothing & Bags"}),
            "category_regions": client.get("/api/regions", params={"category": "Clothing & Bags"}),
            "category_breakdown": client.get("/api/categories", params={"category": "Clothing & Bags"}),
            "category_segments": client.get("/api/segments", params={"category": "Clothing & Bags"}),
            "category_customers": client.get("/api/rfm", params={"category": "Clothing & Bags"}),
            "invalid_quarter": client.get("/api/overview", params={"quarter": "2024-Q5"}),
        }

    assert all(
        response.status_code == 200
        for name, response in responses.items()
        if name != "invalid_quarter"
    )
    assert responses["health"].json()["rows"] == 5
    assert responses["overview"].json()["revenue"] == 176
    assert len(responses["products"].json()) == 3
    assert len(responses["regions"].json()) == 3
    assert responses["segments"].json()
    assert responses["customers"].json()
    assert all(customer["monetary"] > 0 for customer in responses["customers"].json())
    assert sum(segment["revenue"] for segment in responses["segments"].json()) == 176
    assert responses["forecast_comparison"].json()["best_model"] is None
    assert len(responses["forecast"].json()) == 6
    assert set(responses["filters"].json()["categories"]) == {
        "All", "Home & Kitchen", "Clothing & Bags", "Stationery & Crafts",
    }
    assert responses["filters"].json()["quarters"][0]["value"] == "2024-Q2"
    assert responses["filters"].json()["periods"][0]["value"] == "2024-05"
    assert responses["weekly_filters"].json()["grain"] == "week"
    assert all(
        option["start"] <= option["end"]
        for option in responses["weekly_filters"].json()["periods"]
    )
    assert responses["quarterly_filters"].json()["periods"][0]["value"] == "2024-Q2"
    assert responses["period_overview"].json()["revenue"] == 96
    assert sum(item["revenue"] for item in responses["period_trend"].json()) == 96
    assert sum(item["revenue"] for item in responses["period_products"].json()) == 96
    assert sum(item["revenue"] for item in responses["period_regions"].json()) == 96
    assert sum(item["revenue"] for item in responses["period_categories"].json()) == 96
    assert sum(item["revenue"] for item in responses["period_segments"].json()) == 96
    assert sum(item["monetary"] for item in responses["period_customers"].json()) == 96
    assert responses["quarter"].json()["revenue"] == 60
    assert responses["quarter_trend"].json() == [{
        "period": "2024-Q1", "revenue": 60, "orders": 2, "units": 6,
    }]
    assert responses["quarter_regions"].json() == [{
        "region": "United Kingdom",
        "city": "Unknown",
        "location": "United Kingdom",
        "revenue": 60,
        "orders": 2,
        "customers": 2,
    }]
    assert sum(item["customers"] for item in responses["quarter_segments"].json()) == 2
    assert len(responses["quarter_customers"].json()) == 2
    assert len(responses["selected_quarter_forecast"].json()) == 6
    assert responses["selected_quarter_forecast"].json()[0]["period"] == "2024-06"
    assert len(responses["all_quarters_forecast"].json()) == 6
    assert sum(item["revenue"] for item in responses["weekly_trend"].json()) == 176
    assert [item["period"] for item in responses["quarterly_trend"].json()] == ["2024-Q1", "2024-Q2"]
    assert sum(item["revenue"] for item in responses["quarterly_trend"].json()) == 176
    assert len(responses["weekly_forecast"].json()) == 6
    assert responses["weekly_forecast"].json()[0]["period"] == "2024-05-26"
    assert responses["quarterly_forecast"].json() == []
    assert responses["category_overview"].json()["revenue"] == 96
    assert sum(item["revenue"] for item in responses["category_trend"].json()) == 96
    assert len(responses["category_products"].json()) == 1
    assert {item["region"] for item in responses["category_regions"].json()} == {"France"}
    assert [item["category"] for item in responses["category_breakdown"].json()] == ["Clothing & Bags"]
    assert sum(item["customers"] for item in responses["category_segments"].json()) == 2
    assert len(responses["category_customers"].json()) == 2
    assert responses["invalid_quarter"].status_code == 400


def test_private_blob_upload_streams_files_and_deletes_temporary_blobs(monkeypatch):
    csv_data = (
        "Invoice,StockCode,Description,Quantity,InvoiceDate,Price,Customer ID,Country\n"
        "1001,P1,WHITE HANGING HEART T-LIGHT HOLDER,2,2024-01-15,10,101,United Kingdom\n"
    ).encode()
    deleted_paths = []
    streamed_paths = []
    blob_size = {"value": len(csv_data)}

    class BlobError(Exception):
        pass

    class BlobNotFoundError(BlobError):
        pass

    class BlobCredentialsError(BlobError):
        pass

    class Download:
        metadata = SimpleNamespace(size=blob_size["value"])

        async def __aiter__(self):
            yield csv_data

    @asynccontextmanager
    async def stream_blob(pathname, access):
        assert pathname == "uploads/123e4567-e89b-12d3-a456-426614174000/retail.csv"
        assert access == "private"
        streamed_paths.append(pathname)
        yield Download()

    async def delete_blob(pathnames):
        deleted_paths.extend(pathnames)

    async def head_blob(pathname):
        assert pathname == "uploads/123e4567-e89b-12d3-a456-426614174000/retail.csv"
        return SimpleNamespace(size=blob_size["value"])

    fake_blob = SimpleNamespace(
        stream_blob=stream_blob,
        delete_blob=delete_blob,
        head_blob=head_blob,
        BlobError=BlobError,
        BlobNotFoundError=BlobNotFoundError,
        BlobCredentialsError=BlobCredentialsError,
    )
    monkeypatch.setitem(sys.modules, "vercel", SimpleNamespace(blob=fake_blob))

    with TestClient(app) as client:
        response = client.post(
            "/api/upload-from-blob",
            json={
                "files": [{
                    "pathname": "uploads/123e4567-e89b-12d3-a456-426614174000/retail.csv",
                    "filename": "retail.csv",
                }],
            },
        )
        invalid_path = client.post(
            "/api/upload-from-blob",
            json={"files": [{"pathname": "uploads/../retail.csv", "filename": "retail.csv"}]},
        )
        blob_size["value"] = 256 * 1024 * 1024 + 1
        oversized = client.post(
            "/api/upload-from-blob",
            json={
                "files": [{
                    "pathname": "uploads/123e4567-e89b-12d3-a456-426614174000/retail.csv",
                    "filename": "retail.csv",
                }],
            },
        )

    assert response.status_code == 200
    assert response.json()["rows"] == 1
    assert invalid_path.status_code == 400
    assert oversized.status_code == 413
    assert len(streamed_paths) == 1
    assert deleted_paths == [
        "uploads/123e4567-e89b-12d3-a456-426614174000/retail.csv",
        "uploads/123e4567-e89b-12d3-a456-426614174000/retail.csv",
    ]


def test_olist_related_files_upload_as_bundle_and_zip():
    orders = (
        "order_id,customer_id,order_status,order_purchase_timestamp\n"
        "order-1,customer-1,delivered,2018-01-05 10:00:00\n"
        "order-2,customer-2,canceled,2018-01-09 11:00:00\n"
    ).encode()
    items = (
        "order_id,order_item_id,product_id,seller_id,price,freight_value\n"
        "order-1,1,product-1,seller-1,10.00,2.50\n"
        "order-2,1,product-2,seller-2,50.00,8.00\n"
    ).encode()
    products = (
        "product_id,product_category_name\n"
        "product-1,beleza_saude\n"
        "product-2,relogios_presentes\n"
    ).encode()
    customers = (
        "customer_id,customer_unique_id,customer_city,customer_state\n"
        "customer-1,unique-1,sao paulo,SP\n"
        "customer-2,unique-2,rio de janeiro,RJ\n"
    ).encode()
    translations = (
        "product_category_name,product_category_name_english\n"
        "beleza_saude,health_beauty\n"
        "relogios_presentes,watches_gifts\n"
    ).encode()
    ignored = b"review_id,order_id,review_score\nreview-1,order-1,5\n"
    bundle_files = [
        ("file", ("olist_orders_dataset.csv", orders, "text/csv")),
        ("file", ("olist_order_items_dataset.csv", items, "text/csv")),
        ("file", ("olist_products_dataset.csv", products, "text/csv")),
        ("file", ("olist_customers_dataset.csv", customers, "text/csv")),
        ("file", ("product_category_name_translation.csv", translations, "text/csv")),
        ("file", ("olist_order_reviews_dataset.csv", ignored, "text/csv")),
    ]

    with BytesIO() as zipped:
        with ZipFile(zipped, "w", ZIP_DEFLATED) as archive:
            archive.writestr("olist_orders_dataset.csv", orders)
            archive.writestr("olist_order_items_dataset.csv", items)
            archive.writestr("olist_products_dataset.csv", products)
            archive.writestr("olist_customers_dataset.csv", customers)
            archive.writestr("product_category_name_translation.csv", translations)
            archive.writestr("olist_geolocation_dataset.csv", b"ignored,geolocation\n")
        zip_data = zipped.getvalue()

    with TestClient(app) as client:
        uploaded = client.post("/api/upload", files=bundle_files)
        assert uploaded.status_code == 200
        assert uploaded.json()["dataset"] == "Olist e-commerce bundle"
        assert uploaded.json()["rows"] == 1

        overview = client.get("/api/overview").json()
        regions = client.get("/api/regions").json()
        categories = client.get("/api/categories").json()
        filters = client.get("/api/filters").json()
        assert overview["revenue"] == 10
        assert overview["orders"] == 1
        assert overview["customers"] == 1
        assert regions == [{
            "region": "SP",
            "city": "sao paulo",
            "location": "Sao Paulo, SP",
            "revenue": 10,
            "orders": 1,
            "customers": 1,
        }]
        assert categories[0]["category"] == "Health Beauty"
        assert "Health Beauty" in filters["categories"]

        zipped_upload = client.post(
            "/api/upload",
            files={"file": ("olist_bundle.zip", zip_data, "application/zip")},
        )
        assert zipped_upload.status_code == 200
        assert zipped_upload.json()["rows"] == 1


def test_local_vite_ports_are_allowed_by_cors():
    with TestClient(app) as client:
        response = client.options(
            "/api/health",
            headers={
                "Origin": "http://127.0.0.1:5174",
                "Access-Control-Request-Method": "GET",
            },
        )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://127.0.0.1:5174"


def test_snowflake_source_is_used_by_dashboard_endpoints(monkeypatch):
    import pandas as pd
    import app.main as main_module

    sales = pd.DataFrame({
        "order_id": ["SF-1", "SF-2"],
        "order_date": pd.to_datetime(["2025-01-05", "2025-02-05"]),
        "customer_id": ["sf-customer-1", "sf-customer-2"],
        "product_id": ["sf-product-1", "sf-product-2"],
        "product_name": ["Snowflake Widget", "Snowflake Tool"],
        "category": ["Widgets", "Tools"],
        "quantity": [2, 1],
        "unit_price": [10.0, 20.0],
        "region": ["Brazil", "Brazil"],
        "source_sheet": ["Snowflake", "Snowflake"],
        "revenue": [20.0, 20.0],
        "is_return": [False, False],
        "unit_cost": [None, None],
        "city": ["Unknown", "Unknown"],
    })
    refresh_requests = []

    def fake_snowflake_load(force_refresh=False):
        refresh_requests.append(force_refresh)
        return sales

    monkeypatch.setattr(main_module, "load_sales_from_snowflake", fake_snowflake_load)

    with TestClient(app) as client:
        health = client.get("/api/health", params={"source": "snowflake"})
        overview = client.get("/api/overview", params={"source": "snowflake"})
        filters = client.get("/api/filters", params={"source": "snowflake"})
        products = client.get("/api/products", params={"source": "snowflake"})
        export = client.get("/api/export", params={"source": "snowflake"})
        reload_response = client.post("/api/snowflake/reload")

    assert health.json()["source"] == "snowflake"
    assert health.json()["mode"] == "snowflake"
    assert health.json()["rows"] == 2
    assert overview.json()["revenue"] == 40
    assert filters.json()["source"] == "snowflake"
    assert set(filters.json()["categories"]) == {"All", "Tools", "Widgets"}
    assert sum(product["revenue"] for product in products.json()) == 40
    assert "Snowflake Widget" in export.text
    assert reload_response.status_code == 200
    assert refresh_requests[-1] is True


def test_snowflake_source_failure_is_reported_without_local_fallback(monkeypatch):
    import app.main as main_module

    def fail_snowflake_load(force_refresh=False):
        raise RuntimeError("Snowflake credentials are unavailable")

    monkeypatch.setattr(main_module, "load_sales_from_snowflake", fail_snowflake_load)

    with TestClient(app) as client:
        snowflake_response = client.get("/api/overview", params={"source": "snowflake"})
        local_response = client.get("/api/overview", params={"source": "local"})

    assert snowflake_response.status_code == 503
    assert "Snowflake credentials are unavailable" in snowflake_response.json()["detail"]
    assert local_response.status_code == 200


def test_unknown_dashboard_data_source_is_rejected():
    with TestClient(app) as client:
        response = client.get("/api/overview", params={"source": "unknown"})

    assert response.status_code == 400
    assert response.json()["detail"] == "Source must be local, duckdb, or snowflake."


def test_snowflake_loader_normalizes_raw_table_columns(monkeypatch):
    import pandas as pd
    import app.snowflake_service as snowflake_service

    raw_sales = pd.DataFrame({
        "ORDER_ID": ["SF-1"],
        "ORDER_DATE": ["2025-01-05"],
        "CUSTOMER_ID": ["sf-customer-1"],
        "PRODUCT_ID": ["sf-product-1"],
        "PRODUCT_NAME": ["Snowflake Widget"],
        "CATEGORY": [None],
        "QUANTITY": [2],
        "UNIT_PRICE": [10.0],
        "REGION": ["Brazil"],
        "SOURCE_SHEET": ["Snowflake"],
        "REVENUE": [20.0],
        "IS_RETURN": [False],
        "UNIT_COST": [None],
    })

    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def execute(self, query):
            assert "SALES_INTELLIGENCE.RAW.SALES_TRANSACTIONS" in query

        def fetch_pandas_all(self):
            return raw_sales

    class FakeConnection:
        def cursor(self):
            return FakeCursor()

        def close(self):
            pass

    monkeypatch.setattr(snowflake_service, "_cached_sales", None)
    monkeypatch.setattr(snowflake_service, "_cache_loaded_at", 0.0)
    monkeypatch.setattr(snowflake_service, "get_connection", lambda: FakeConnection())

    sales = snowflake_service.load_sales_from_snowflake(force_refresh=True)

    assert sales.loc[0, "order_id"] == "SF-1"
    assert sales.loc[0, "order_date"] == pd.Timestamp("2025-01-05")
    assert sales.loc[0, "revenue"] == 20
    assert sales.loc[0, "category"] == "Unclassified"
    assert sales.loc[0, "city"] == "Unknown"
