"""Prepare the bundled UCI workbook as a normalized CSV for Snowflake loading."""
from pathlib import Path
import sys
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.data import load_sales, DATA_DIR

out = DATA_DIR / "uci_online_retail_ii_normalized.csv"
df = load_sales()
df.to_csv(out, index=False)
print(f"Prepared {len(df):,} rows: {out}")
print("CSV columns:", ", ".join(df.columns))
print("Currency: GBP | Source: UCI Online Retail II")
