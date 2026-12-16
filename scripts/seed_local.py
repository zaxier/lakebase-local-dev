#!/usr/bin/env python3
"""Seed clearly synthetic fixtures into a local development database.

Intended ONLY for local Docker PostgreSQL or native PGlite (`make dev-local SEED=1`
or `make seed-local`). Refuses to connect to Lakebase or any non-local host.

Connection settings (PGHOST, PGPORT, PGUSER, PGPASSWORD, PGDATABASE, PGSSLMODE,
DB_SCHEMA) are read from the environment.
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from decimal import Decimal
import json
import os
import re
import sys
import time

DEFAULT_SCHEMA = "ecommerce"
ALLOWED_LOCAL_HOSTS = frozenset({"postgres", "localhost", "127.0.0.1", "::1"})

SYNTHETIC_CUSTOMERS = [
    (1, "Customer-1", "customer-1@example.test"),
    (2, "Customer-2", "customer-2@example.test"),
]

SYNTHETIC_PRODUCTS = [
    (1, "Product-1", Decimal("10.00"), "Category-A", "Synthetic test item 1 (SYN-001 — local dev fixture)."),
    (2, "Product-2", Decimal("20.00"), "Category-A", "Synthetic test item 2 (SYN-002 — local dev fixture)."),
    (3, "Product-3", Decimal("30.00"), "Category-A", "Synthetic test item 3 (SYN-003 — local dev fixture)."),
    (4, "Product-4", Decimal("40.00"), "Category-B", "Synthetic test item 4 (SYN-004 — local dev fixture)."),
    (5, "Product-5", Decimal("50.00"), "Category-B", "Synthetic test item 5 (SYN-005 — local dev fixture)."),
    (6, "Product-6", Decimal("60.00"), "Category-B", "Synthetic test item 6 (SYN-006 — local dev fixture)."),
]

SYNTHETIC_WAREHOUSE = "Local-Warehouse"
SYNTHETIC_INVENTORY_QTY = 50
SYNTHETIC_REORDER_LEVEL = 10

# (order_id, customer_id, product_id, quantity, status, days_ago)
SYNTHETIC_ORDERS = [
    (1, 1, 1, 2, "delivered", 2),
    (2, 1, 4, 1, "shipped", 1),
]

# Intentionally leave ecommerce.reviews empty. Local synthetic fixtures commonly
# seed core catalog, inventory, customer, and order tables while omitting
# secondary tables like reviews — which is why a breaking NOT NULL migration on
# ecommerce.reviews without a default or backfill passes locally against
# synthetic fixtures yet fails immediately against real production rows on a
# Lakebase branch.


class LocalSeedSafetyError(RuntimeError):
    """Raised when the target environment is not a local development database."""


def validate_local_target(env: Mapping[str, str]) -> str:
    """Verify the environment targets local Postgres/PGlite and never Lakebase."""
    if env.get("ENDPOINT_NAME", "").strip():
        raise LocalSeedSafetyError(
            "Refusing to seed: ENDPOINT_NAME is set (Lakebase target detected)."
        )
    if env.get("DATABRICKS_APP_NAME", "").strip():
        raise LocalSeedSafetyError(
            "Refusing to seed: DATABRICKS_APP_NAME is set (deployed app target detected)."
        )
    if env.get("DB_MODE", "").strip().lower() == "lakebase":
        raise LocalSeedSafetyError("Refusing to seed: DB_MODE is set to 'lakebase'.")

    host = env.get("PGHOST", "").strip().lower()
    if not host:
        raise LocalSeedSafetyError("Refusing to seed: PGHOST is not set.")
    if "databricks.com" in host or ".database." in host:
        raise LocalSeedSafetyError(
            f"Refusing to seed Lakebase/remote host PGHOST={host!r}; local seeding is restricted to local databases."
        )
    if host not in ALLOWED_LOCAL_HOSTS:
        allowed = ", ".join(sorted(ALLOWED_LOCAL_HOSTS))
        raise LocalSeedSafetyError(
            f"Refusing to seed non-local PGHOST={host!r}; allowed local hosts: {allowed}."
        )

    sslmode = env.get("PGSSLMODE", "").strip().lower()
    if sslmode and sslmode != "disable":
        raise LocalSeedSafetyError(
            f"Refusing to seed with PGSSLMODE={sslmode!r}; local seeding requires PGSSLMODE=disable."
        )

    return host


def _connect(env: Mapping[str, str]):
    import psycopg

    host = validate_local_target(env)
    port = int(env.get("PGPORT", "5432"))
    database = env.get("PGDATABASE", "datacart")
    user = env.get("PGUSER", "datacart")
    password = env.get("PGPASSWORD", "datacart")

    for attempt in range(4):
        try:
            return psycopg.connect(
                host=host,
                port=port,
                dbname=database,
                user=user,
                password=password,
                sslmode="disable",
                connect_timeout=10,
            )
        except psycopg.OperationalError:
            if attempt == 3:
                raise
            time.sleep(0.5 * (attempt + 1))
    raise AssertionError("unreachable")


def seed_local(schema: str = DEFAULT_SCHEMA, env: Mapping[str, str] | None = None) -> dict[str, int]:
    """Idempotently seed synthetic fixtures into the local database."""
    from psycopg import sql

    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", schema):
        raise ValueError(f"Invalid schema identifier: {schema!r}")

    target_env = os.environ if env is None else env
    validate_local_target(target_env)
    schema_id = sql.Identifier(schema)

    with _connect(target_env) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('datacart-local-synthetic-seed'))")

        existing_products = conn.execute(
            sql.SQL("SELECT COUNT(*) FROM {}.products").format(schema_id)
        ).fetchone()[0]

        has_reviews_table = bool(
            conn.execute(
                """
                SELECT 1
                FROM information_schema.tables
                WHERE table_schema = %s AND table_name = 'reviews'
                """,
                (schema,),
            ).fetchone()
        )

        if existing_products > 0:
            seeded = False
        else:
            seeded = True
            has_description_col = bool(
                conn.execute(
                    """
                    SELECT 1
                    FROM information_schema.columns
                    WHERE table_schema = %s
                      AND table_name = 'products'
                      AND column_name = 'description'
                    """,
                    (schema,),
                ).fetchone()
            )
            prices_by_id = {p[0]: p[2] for p in SYNTHETIC_PRODUCTS}

            with conn.cursor() as cur:
                cur.executemany(
                    sql.SQL(
                        "INSERT INTO {}.customers(id, name, email) "
                        "VALUES (%s, %s, %s) ON CONFLICT (id) DO NOTHING"
                    ).format(schema_id),
                    SYNTHETIC_CUSTOMERS,
                )
                cur.executemany(
                    sql.SQL(
                        "INSERT INTO {}.products(id, name, price, category) "
                        "VALUES (%s, %s, %s, %s) ON CONFLICT (id) DO NOTHING"
                    ).format(schema_id),
                    [(p[0], p[1], p[2], p[3]) for p in SYNTHETIC_PRODUCTS],
                )
                if has_description_col:
                    cur.executemany(
                        sql.SQL(
                            "UPDATE {}.products SET description = %s "
                            "WHERE id = %s AND description IS NULL"
                        ).format(schema_id),
                        [(p[4], p[0]) for p in SYNTHETIC_PRODUCTS],
                    )
                cur.executemany(
                    sql.SQL(
                        "INSERT INTO {}.inventory(id, product_id, quantity, warehouse, reorder_level) "
                        "VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING"
                    ).format(schema_id),
                    [
                        (
                            p[0],
                            p[0],
                            SYNTHETIC_INVENTORY_QTY,
                            SYNTHETIC_WAREHOUSE,
                            SYNTHETIC_REORDER_LEVEL,
                        )
                        for p in SYNTHETIC_PRODUCTS
                    ],
                )
                for oid, customer_id, product_id, qty, status, days_ago in SYNTHETIC_ORDERS:
                    unit_price = prices_by_id[product_id]
                    total = unit_price * qty
                    cur.execute(
                        sql.SQL(
                            "INSERT INTO {}.orders"
                            "(id, customer_id, product_id, quantity, total, currency, status, order_date) "
                            "VALUES (%s, %s, %s, %s, %s, 'USD', %s, NOW() - (%s * INTERVAL '1 day')) "
                            "ON CONFLICT (id) DO NOTHING"
                        ).format(schema_id),
                        (oid, customer_id, product_id, qty, total, status, days_ago),
                    )
                    cur.execute(
                        sql.SQL(
                            "INSERT INTO {}.order_items"
                            "(id, order_id, product_id, quantity, unit_price, line_total) "
                            "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (id) DO NOTHING"
                        ).format(schema_id),
                        (oid, oid, product_id, qty, unit_price, total),
                    )

                for table in ("customers", "products", "inventory", "orders", "order_items"):
                    sequence = cur.execute(
                        "SELECT pg_get_serial_sequence(%s, 'id')", (f"{schema}.{table}",)
                    ).fetchone()[0]
                    max_id = cur.execute(
                        sql.SQL("SELECT COALESCE(MAX(id), 0) FROM {}.{}").format(
                            schema_id, sql.Identifier(table)
                        )
                    ).fetchone()[0]
                    if sequence and max_id > 0:
                        cur.execute("SELECT setval(%s, %s, true)", (sequence, max_id))

        tables = ["customers", "products", "inventory", "orders", "order_items"]
        if has_reviews_table:
            tables.append("reviews")
        counts = {
            table: conn.execute(
                sql.SQL("SELECT COUNT(*) FROM {}.{}").format(schema_id, sql.Identifier(table))
            ).fetchone()[0]
            for table in tables
        }

    if seeded:
        print("Seeded synthetic local fixtures (ecommerce.reviews intentionally left empty):")
    else:
        print(
            f"Local database already contains {existing_products} product(s); "
            "skipping synthetic seed."
        )
    print(json.dumps(counts, indent=2))
    return counts


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--schema",
        default=os.environ.get("DB_SCHEMA", DEFAULT_SCHEMA),
        help="Target schema (default: ecommerce)",
    )
    args = parser.parse_args()
    try:
        seed_local(schema=args.schema)
    except LocalSeedSafetyError as error:
        print(f"seed-local safety guard: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
