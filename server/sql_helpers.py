"""Shared SQL CTE fragments so shop, cart, and insights aggregate consistently."""


def stock_cte(schema: str, *, include_warehouse: bool = False) -> str:
    """Per-product aggregated stock across warehouses."""
    warehouse_col = ",\n                   MIN(warehouse) AS warehouse" if include_warehouse else ""
    return f"""stock AS (
            SELECT product_id,
                   SUM(quantity)::int AS stock,
                   SUM(reorder_level)::int AS reorder_level{warehouse_col}
            FROM {schema}.inventory
            GROUP BY product_id
        )"""


def ratings_cte(schema: str) -> str:
    """Per-product average rating and review count."""
    return f"""ratings AS (
            SELECT product_id,
                   ROUND(AVG(rating)::numeric, 1)::float8 AS avg_rating,
                   COUNT(*)::int AS review_count
            FROM {schema}.reviews
            GROUP BY product_id
        )"""


def promos_cte(schema: str, promo_table: str) -> str:
    """Highest active discount per product (non-null discounts preferred)."""
    return f"""promos AS (
            SELECT DISTINCT ON (product_id)
                   product_id,
                   badge_text,
                   discount_pct::float8 AS discount_pct,
                   sale_price::float8 AS sale_price
            FROM {schema}.{promo_table}
            WHERE is_active = true
            ORDER BY product_id, discount_pct DESC NULLS LAST
        )"""
