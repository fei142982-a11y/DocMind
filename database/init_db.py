from __future__ import annotations

import os
import time
from pathlib import Path
import psycopg


def _connect_with_retry(dsn: str, attempts: int = 20, delay: float = 0.5) -> psycopg.Connection:
    last_exc: Exception | None = None
    for _ in range(attempts):
        try:
            return psycopg.connect(dsn, autocommit=True)
        except psycopg.OperationalError as exc:
            last_exc = exc
            time.sleep(delay)
    raise RuntimeError(f"Unable to connect to PostgreSQL after {attempts} retries: {last_exc}")


def main() -> None:
    pg_dsn = os.getenv("PG_DSN", "postgresql://postgres:postgres@127.0.0.1:5432/docmind")
    admin_dsn = pg_dsn.rsplit("/", 1)[0] + "/postgres"
    db_name = pg_dsn.rsplit("/", 1)[1].split("?")[0]
    schema_path = Path(__file__).resolve().parent / "01_schema.sql"

    with _connect_with_retry(admin_dsn) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s;", (db_name,))
            if not cur.fetchone():
                cur.execute(f"CREATE DATABASE {db_name} ENCODING 'UTF8';")
                print(f"[OK] Created database '{db_name}'")

    schema_sql = schema_path.read_text(encoding="utf-8")
    with _connect_with_retry(pg_dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(schema_sql)
            cur.execute(
                "SELECT extname, extversion FROM pg_extension WHERE extname IN ('vector', 'pgcrypto') ORDER BY extname;"
            )
            exts = cur.fetchall()
            cur.execute(
                "SELECT indexname FROM pg_indexes WHERE tablename = 'document_chunks' ORDER BY indexname;"
            )
            idxs = [r[0] for r in cur.fetchall()]
    print("[OK] Extensions:", exts)
    print("[OK] Chunk indexes:", idxs)


if __name__ == "__main__":
    main()
