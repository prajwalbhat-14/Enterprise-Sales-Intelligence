import os
from dotenv import load_dotenv
load_dotenv()
APP_MODE=os.getenv("APP_MODE","demo").lower()
SNOWFLAKE_CONFIG={k:os.getenv(v) for k,v in {
 "account":"SNOWFLAKE_ACCOUNT","user":"SNOWFLAKE_USER","password":"SNOWFLAKE_PASSWORD",
 "warehouse":"SNOWFLAKE_WAREHOUSE","database":"SNOWFLAKE_DATABASE","schema":"SNOWFLAKE_SCHEMA","role":"SNOWFLAKE_ROLE"}.items() if os.getenv(v)}
