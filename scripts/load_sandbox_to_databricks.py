"""One-off workaround: load the local `fivetran debug` DuckDB sandbox
(files/warehouse.db, schema `tester`) directly into a real Databricks Unity
Catalog schema (`{catalog}.github_activity_raw`), bypassing `fivetran
deploy` entirely. Useful while a live Fivetran deploy issue is unresolved --
this is not a replacement for the real Fivetran -> Databricks path, just a
way to unblock dbt work in the meantime.

Usage (run from inside github-activity-fivetran, with its venv activated):

    pip install -r requirements-dev.txt
    export DBT_DATABRICKS_HOST=<workspace-host>
    export DBT_DATABRICKS_HTTP_PATH=<sql-warehouse-http-path>
    export DBT_DATABRICKS_TOKEN=<personal-access-token>
    export DBT_DATABRICKS_CATALOG=main   # optional, defaults to main
    python scripts/load_sandbox_to_databricks.py
"""

from __future__ import annotations

import os

import duckdb
from databricks import sql

DUCKDB_PATH = "files/warehouse.db"
DUCKDB_SCHEMA = "tester"
TARGET_SCHEMA = "github_activity_raw"
TABLES = ["repos", "commits", "pull_requests", "issues"]
BATCH_SIZE = 500

TYPE_MAP = {
    "VARCHAR": "STRING",
    "BIGINT": "BIGINT",
    "INTEGER": "INT",
    "BOOLEAN": "BOOLEAN",
    "DOUBLE": "DOUBLE",
    "TIMESTAMP WITH TIME ZONE": "TIMESTAMP",
    "TIMESTAMP": "TIMESTAMP",
}


def databricks_type(duckdb_type: str) -> str:
    if duckdb_type not in TYPE_MAP:
        raise ValueError(f"No Databricks type mapping for DuckDB type {duckdb_type!r}")
    return TYPE_MAP[duckdb_type]


def load_table(duck: duckdb.DuckDBPyConnection, cur, catalog: str, table: str) -> None:
    columns = duck.sql(
        f"""
        select column_name, data_type
        from information_schema.columns
        where table_schema = '{DUCKDB_SCHEMA}' and table_name = '{table}'
        order by ordinal_position
        """
    ).fetchall()

    col_names = [name for name, _ in columns]
    col_defs = ", ".join(f"`{name}` {databricks_type(dtype)}" for name, dtype in columns)
    full_table = f"{catalog}.{TARGET_SCHEMA}.{table}"

    print(f"Creating {full_table} ...")
    cur.execute(f"CREATE OR REPLACE TABLE {full_table} ({col_defs})")

    rows = duck.sql(f"select {', '.join(col_names)} from {DUCKDB_SCHEMA}.{table}").fetchall()
    total = len(rows)
    print(f"Loading {total} rows into {full_table} ...")

    row_placeholder = "(" + ", ".join(["?"] * len(col_names)) + ")"

    for start in range(0, total, BATCH_SIZE):
        batch = rows[start : start + BATCH_SIZE]
        values_sql = ", ".join([row_placeholder] * len(batch))
        params = [value for row in batch for value in row]
        cur.execute(f"INSERT INTO {full_table} VALUES {values_sql}", params)
        print(f"  {table}: {min(start + BATCH_SIZE, total)}/{total}")


def main() -> None:
    host = os.environ["DBT_DATABRICKS_HOST"]
    http_path = os.environ["DBT_DATABRICKS_HTTP_PATH"]
    token = os.environ["DBT_DATABRICKS_TOKEN"]
    catalog = os.environ.get("DBT_DATABRICKS_CATALOG", "main")

    duck = duckdb.connect(DUCKDB_PATH, read_only=True)

    with sql.connect(server_hostname=host, http_path=http_path, access_token=token) as conn:
        with conn.cursor() as cur:
            cur.execute(f"CREATE SCHEMA IF NOT EXISTS {catalog}.{TARGET_SCHEMA}")
            for table in TABLES:
                load_table(duck, cur, catalog, table)

    print("Done.")


if __name__ == "__main__":
    main()
