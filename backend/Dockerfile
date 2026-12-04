FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY data/uci_online_retail_ii_normalized.csv ./data/uci_online_retail_ii_normalized.csv
COPY data/sales_intelligence.duckdb ./data/sales_intelligence.duckdb
COPY data/uci_online_retail_ii_report.json ./data/uci_online_retail_ii_report.json

EXPOSE 80

CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-80}"]
