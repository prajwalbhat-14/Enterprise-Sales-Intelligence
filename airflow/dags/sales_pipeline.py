from datetime import datetime
from airflow import DAG
from airflow.operators.bash import BashOperator
with DAG('sales_intelligence_daily',start_date=datetime(2025,1,1),schedule='@daily',catchup=False,tags=['sales','snowflake']) as dag:
    validate_source=BashOperator(task_id='validate_source',bash_command='python -c "import os; assert os.path.exists('../backend/data/sales.csv')"')
    run_transform=BashOperator(task_id='run_dbt_transformations',bash_command='cd ../dbt && dbt run --profiles-dir .')
    validate_source >> run_transform
