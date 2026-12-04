FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY data/online_retail_II.xlsx ./data/online_retail_II.xlsx
RUN python -c "from app.data import load_sales; load_sales(); from app.duckdb_service import duckdb_service; duckdb_service.ensure_initialized()" \
    && rm data/online_retail_II.xlsx

EXPOSE 80

CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-80}"]
