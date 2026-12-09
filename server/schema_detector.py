import time
import threading
import logging
from contextlib import nullcontext
from server.db import DB_SCHEMA, IS_PGLITE, read_connection

logger = logging.getLogger(__name__)

_cache: dict[str, set[str]] = {}
_cache_ts: float = 0
_cache_gen: int = 0
_refreshing = False
_refresh_lock = threading.Lock()
CACHE_TTL = 30


def _refresh_cache(connection=None):
    global _cache, _cache_ts
    with _refresh_lock:
        start_gen = _cache_gen
    # PGlite has a one-connection pool, so reuse the caller's transaction rather
    # than waiting for a second slot. PostgreSQL and Lakebase keep a separate
    # connection so a failed lookup cannot abort the caller's transaction.
    if not IS_PGLITE:
        connection = None
    with (nullcontext(connection) if connection is not None else read_connection()) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT table_name, column_name "
                "FROM information_schema.columns "
                "WHERE table_schema = %s "
                "ORDER BY table_name, ordinal_position",
                (DB_SCHEMA,),
            )
            tables: dict[str, set[str]] = {}
            for table_name, column_name in cur.fetchall():
                tables.setdefault(table_name, set()).add(column_name)
    with _refresh_lock:
        # Discard stale snapshots if invalidate_cache() ran while this query was in flight.
        if _cache_gen == start_gen:
            _cache = tables
            _cache_ts = time.monotonic()


def _refresh_in_background():
    global _refreshing
    try:
        _refresh_cache(None)
    except Exception as e:
        logger.warning(f"Background schema refresh failed: {e}")
    finally:
        with _refresh_lock:
            _refreshing = False


def get_schema(connection=None) -> dict[str, set[str]]:
    global _refreshing
    if CACHE_TTL <= 0 or not _cache_ts:
        try:
            _refresh_cache(connection)
        except Exception as e:
            logger.warning(f"Schema detection failed: {e}")
            if _cache:
                return _cache
            raise
    elif time.monotonic() - _cache_ts >= CACHE_TTL:
        if IS_PGLITE:
            try:
                _refresh_cache(connection)
            except Exception as e:
                logger.warning(f"Schema detection failed: {e}")
        else:
            start_thread = False
            with _refresh_lock:
                if not _refreshing:
                    _refreshing = True
                    start_thread = True
            if start_thread:
                try:
                    threading.Thread(target=_refresh_in_background, daemon=True).start()
                except Exception as e:
                    with _refresh_lock:
                        _refreshing = False
                    logger.warning(f"Could not start schema refresh thread: {e}")
    return _cache


def invalidate_cache():
    global _cache_ts, _cache_gen
    with _refresh_lock:
        _cache_gen += 1
        _cache_ts = 0


def table_exists(table: str, connection=None) -> bool:
    return table in get_schema(connection)


def column_exists(table: str, column: str, connection=None) -> bool:
    schema = get_schema(connection)
    return table in schema and column in schema[table]


# Columns the storefront reads from reviews. A pre-existing table missing any of
# them is treated as unavailable so reads and inserts cannot fail on a mismatch.
REVIEW_COLUMNS = ("product_id", "customer_id", "rating", "title", "comment", "review_date")

# Columns required on an optional promotions table.
PROMO_COLUMNS = ("product_id", "badge_text", "discount_pct", "sale_price", "is_active")


def reviews_available() -> bool:
    return table_exists("reviews") and all(column_exists("reviews", c) for c in REVIEW_COLUMNS)


def _has_promo_columns(table: str, schema: dict[str, set[str]]) -> bool:
    cols = schema.get(table)
    return cols is not None and all(c in cols for c in PROMO_COLUMNS)


def get_features() -> dict:
    return {
        "reviews_active": reviews_available(),
        "loyalty_active": table_exists("loyalty_members") and column_exists("customers", "loyalty_points"),
        "exchange_rates_active": table_exists("exchange_rates"),
        "order_priority_active": column_exists("orders", "priority") if table_exists("orders") else False,
        "email_verified_active": column_exists("customers", "email_verified"),
        "orders_available": table_exists("orders"),
        "order_items_available": table_exists("order_items"),
        "promotions_active": get_promotions_table() is not None,
        "demand_active": get_demand_table() is not None,
        "insights_active": table_exists("orders") and table_exists("order_items"),
        "review_posting_active": reviews_available(),
    }


def get_promotions_table(connection=None) -> str | None:
    """Return the actual promotions table name when it exposes the expected columns.

    Prefers the canonical names (`promotions_synced_prod`, then `promotions`),
    but falls back to any table whose name contains "promotions" so the
    storefront still works if the synced table was named slightly differently.
    """
    schema = get_schema(connection)
    for name in ("promotions_synced_prod", "promotions"):
        if _has_promo_columns(name, schema):
            return name
    matches = sorted(
        t for t in schema if "promotions" in t.lower() and _has_promo_columns(t, schema)
    )
    return matches[0] if matches else None


def get_demand_table() -> str | None:
    """Return an optional externally maintained product-demand table name, or None.

    Prefers the canonical synced names, then falls back to any table whose name
    contains "product_demand" — so the Supplier View lights up regardless of the
    exact synced-table name chosen when the sync was created.
    """
    for name in ("product_demand_synced_prod", "product_demand_synced", "product_demand"):
        if table_exists(name):
            return name
    matches = sorted(t for t in get_schema() if "product_demand" in t.lower())
    return matches[0] if matches else None
