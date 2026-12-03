USE DATABASE SALES_INTELLIGENCE;

CREATE STAGE IF NOT EXISTS RAW.UCI_ONLINE_RETAIL_STAGE;

-- First create the normalized CSV from the bundled workbook with:
-- .\backend\.venv\Scripts\python.exe .\scripts\prepare_dataset.py
-- Upload backend/data/uci_online_retail_ii_normalized.csv to RAW.UCI_ONLINE_RETAIL_STAGE
-- in Snowsight (Data > Databases > SALES_INTELLIGENCE > RAW > Stages).

COPY INTO RAW.SALES_TRANSACTIONS
    (ORDER_ID, ORDER_DATE, CUSTOMER_ID, PRODUCT_ID, PRODUCT_NAME, CATEGORY,
     QUANTITY, UNIT_PRICE, REGION, SOURCE_SHEET, REVENUE, IS_RETURN, UNIT_COST)
FROM (
    SELECT $1, $2::TIMESTAMP_NTZ, $3, $4, $5, $6,
           $7::NUMBER(12,2), $8::NUMBER(12,4), $9, $10,
           $11::NUMBER(18,4), $12::BOOLEAN, $13::NUMBER(12,4)
    FROM @RAW.UCI_ONLINE_RETAIL_STAGE
)
FILE_FORMAT = (FORMAT_NAME = RAW.SALES_CSV_FORMAT)
ON_ERROR = 'ABORT_STATEMENT';
