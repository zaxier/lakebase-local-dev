"""Store insights computed live in SQL from orders, order items, inventory and reviews.

Nothing is materialized: every request reads the current tables, so `refreshed_at` is
the time the query ran. Cancelled orders are excluded from sales figures. Reviews are
optional and only contribute ratings when the reviews table exists.
"""

from fastapi import APIRouter

from server.db import DB_SCHEMA, read_connection
from server.schema_detector import reviews_available, table_exists
from server.sql_helpers import ratings_cte as build_ratings_cte, stock_cte as build_stock_cte

router = APIRouter()


@router.get("/insights")
def get_insights():
    """Per-product sales, stock and rating figures, ranked by all-time units sold."""
    if not (table_exists("orders") and table_exists("order_items")):
        return {"available": False, "products": []}

    reviews_active = reviews_available()
    if reviews_active:
        ratings_cte = f",\n        {build_ratings_cte(DB_SCHEMA)}"
        ratings_join = "LEFT JOIN ratings rt ON rt.product_id = p.id"
        avg_rating = "COALESCE(rt.avg_rating, 0)"
        review_count = "COALESCE(rt.review_count, 0)"
    else:
        ratings_cte = ""
        ratings_join = ""
        avg_rating = "0"
        review_count = "0"

    query = f"""
        WITH sales AS (
            SELECT oi.product_id,
                   SUM(oi.quantity)::int AS units_sold,
                   SUM(oi.line_total) AS revenue,
                   COUNT(DISTINCT oi.order_id)::int AS order_count,
                   COALESCE(SUM(oi.quantity) FILTER (
                       WHERE o.order_date >= now() - interval '30 days'), 0)::int AS units_sold_30d,
                   COALESCE(SUM(oi.line_total) FILTER (
                       WHERE o.order_date >= now() - interval '30 days'), 0) AS revenue_30d
            FROM {DB_SCHEMA}.order_items oi
            JOIN {DB_SCHEMA}.orders o ON o.id = oi.order_id
            WHERE o.status <> 'cancelled'
            GROUP BY oi.product_id
        ),
        {build_stock_cte(DB_SCHEMA)}{ratings_cte}
        SELECT p.id AS product_id,
               p.name,
               p.category,
               p.price,
               COALESCE(s.units_sold, 0) AS units_sold,
               COALESCE(s.revenue, 0) AS revenue,
               COALESCE(s.order_count, 0) AS order_count,
               COALESCE(s.units_sold_30d, 0) AS units_sold_30d,
               COALESCE(s.revenue_30d, 0) AS revenue_30d,
               ROW_NUMBER() OVER (
                   ORDER BY COALESCE(s.units_sold, 0) DESC, COALESCE(s.revenue, 0) DESC, p.id
               )::int AS sales_rank,
               COALESCE(st.stock, 0) AS stock_on_hand,
               COALESCE(st.reorder_level, 0) AS reorder_level,
               CASE
                   WHEN COALESCE(st.stock, 0) <= 0 THEN 'out'
                   WHEN COALESCE(st.stock, 0) <= COALESCE(st.reorder_level, 0) THEN 'low'
                   ELSE 'ok'
               END AS stock_status,
               {avg_rating} AS avg_rating,
               {review_count} AS review_count,
               now() AS refreshed_at
        FROM {DB_SCHEMA}.products p
        LEFT JOIN sales s ON s.product_id = p.id
        LEFT JOIN stock st ON st.product_id = p.id
        {ratings_join}
        ORDER BY sales_rank
    """

    with read_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(query)
            cols = [d.name for d in cur.description]
            products = [dict(zip(cols, row)) for row in cur.fetchall()]

    return {"available": True, "products": products}
