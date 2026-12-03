USE DATABASE SALES_INTELLIGENCE;

-- Canonical columns exported from the UCI Online Retail II workbook.
-- The source has no product category or unit-cost fields; CATEGORY is retained
-- as 'Unclassified' for the app's common schema and UNIT_COST remains NULL.
CREATE TABLE IF NOT EXISTS RAW.SALES_TRANSACTIONS (
    ORDER_ID VARCHAR NOT NULL,
    ORDER_DATE TIMESTAMP_NTZ,
    CUSTOMER_ID VARCHAR,
    PRODUCT_ID VARCHAR,
    PRODUCT_NAME VARCHAR,
    CATEGORY VARCHAR DEFAULT 'Unclassified',
    QUANTITY NUMBER(12,2),
    UNIT_PRICE NUMBER(12,4),
    REGION VARCHAR,
    SOURCE_SHEET VARCHAR,
    IS_RETURN BOOLEAN,
    REVENUE NUMBER(18,4),
    UNIT_COST NUMBER(12,4),
    LOADED_AT TIMESTAMP_NTZ DEFAULT CURRENT_TIMESTAMP()
);

CREATE FILE FORMAT IF NOT EXISTS RAW.SALES_CSV_FORMAT
    TYPE=CSV SKIP_HEADER=1 FIELD_OPTIONALLY_ENCLOSED_BY='"'
    NULL_IF=('','NULL','null') EMPTY_FIELD_AS_NULL=TRUE
    DATE_FORMAT='AUTO' TIMESTAMP_FORMAT='AUTO';

-- Upload backend/data/uci_online_retail_II_normalized.csv to an internal stage,
-- then COPY INTO this table using the matching column order in the CSV export.
