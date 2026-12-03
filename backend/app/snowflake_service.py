from .config import SNOWFLAKE_CONFIG

def get_connection():
    if not SNOWFLAKE_CONFIG or not all(k in SNOWFLAKE_CONFIG for k in ["account","user","password"]):
        raise RuntimeError("Snowflake is not configured. Add credentials to backend/.env or use APP_MODE=demo.")
    import snowflake.connector
    return snowflake.connector.connect(**SNOWFLAKE_CONFIG)

def test_connection():
    conn=get_connection()
    try:
        cur=conn.cursor(); cur.execute("SELECT CURRENT_VERSION(), CURRENT_DATABASE(), CURRENT_WAREHOUSE()")
        row=cur.fetchone()
        return {"connected":True,"version":row[0],"database":row[1],"warehouse":row[2]}
    finally: conn.close()
