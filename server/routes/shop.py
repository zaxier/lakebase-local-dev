import logging
from fastapi import APIRouter, Query, HTTPException
from psycopg import errors as pg_errors
from pydantic import BaseModel, ConfigDict, Field

from server.db import DB_SCHEMA, pool, read_connection
from server.routes.cart import DEMO_CUSTOMER_ID
from server.schema_detector import (
    table_exists,
    column_exists,
    get_promotions_table,
    invalidate_cache,
    reviews_available,
)
from server.sql_helpers import promos_cte, ratings_cte, stock_cte

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/shop")


class ReviewIn(BaseModel):
    """A shopper review. Surrounding whitespace is stripped before the length checks."""

    model_config = ConfigDict(str_strip_whitespace=True)

    rating: int = Field(ge=1, le=5)
    title: str | None = Field(default=None, max_length=120)
    comment: str = Field(min_length=1, max_length=2000)


def _has_purchased(cur, customer_id: int, product_id: int) -> bool:
    """Return True when the customer has a non-cancelled order for the product."""
    if table_exists("order_items", cur.connection):
        cur.execute(
            f"""
            SELECT EXISTS (
                SELECT 1
                FROM {DB_SCHEMA}.orders o
                LEFT JOIN {DB_SCHEMA}.order_items oi ON oi.order_id = o.id
                WHERE o.customer_id = %s
                  AND o.status <> 'cancelled'
                  AND (o.product_id = %s OR oi.product_id = %s)
            )
            """,
            (customer_id, product_id, product_id),
        )
    else:
        cur.execute(
            f"""
            SELECT EXISTS (
                SELECT 1
                FROM {DB_SCHEMA}.orders o
                WHERE o.customer_id = %s
                  AND o.status <> 'cancelled'
                  AND o.product_id = %s
            )
            """,
            (customer_id, product_id),
        )
    row = cur.fetchone()
    return bool(row and row[0])


def _run_list_products(
    *,
    category: str,
    search: str,
    limit: int,
    offset: int,
    reviews_active: bool,
    loyalty_active: bool,
    description_active: bool,
    promo_table: str | None,
) -> dict:
    conditions = []
    params: list = []
    if category:
        conditions.append("p.category = %s")
        params.append(category)
    if search:
        conditions.append("p.name ILIKE %s")
        params.append(f"%{search}%")

    where = ("WHERE " + " AND ".join(conditions)) if conditions else ""

    description_select = ", p.description" if description_active else ""
    loyalty_select = ", FLOOR(p.price)::INT AS loyalty_points_earned" if loyalty_active else ""

    ctes = [stock_cte(DB_SCHEMA)]
    if reviews_active:
        ctes.append(ratings_cte(DB_SCHEMA))
        ratings_join = "LEFT JOIN ratings rt ON rt.product_id = p.id"
        review_select = ", COALESCE(rt.avg_rating, 0) AS avg_rating, COALESCE(rt.review_count, 0) AS review_count"
    else:
        ratings_join = ""
        review_select = ", 0 AS avg_rating, 0 AS review_count"

    if promo_table:
        ctes.append(promos_cte(DB_SCHEMA, promo_table))
        promos_join = "LEFT JOIN promos pr ON pr.product_id = p.id"
        promo_select = ", pr.badge_text, pr.discount_pct, pr.sale_price"
    else:
        promos_join = ""
        promo_select = ""

    ctes.append(
        f"""filtered AS (
            SELECT p.id, p.name, p.price::float8 AS price, p.category,
                   COALESCE(st.stock, 0) AS stock,
                   st.reorder_level
                   {description_select}
                   {review_select}
                   {loyalty_select}
                   {promo_select}
            FROM {DB_SCHEMA}.products p
            LEFT JOIN stock st ON st.product_id = p.id
            {ratings_join}
            {promos_join}
            {where}
        )"""
    )

    query = f"""
        WITH {", ".join(ctes)}
        SELECT json_build_object(
            'products', COALESCE(
                (SELECT json_agg(t ORDER BY t.id)
                 FROM (SELECT * FROM filtered ORDER BY id LIMIT %s OFFSET %s) t),
                '[]'::json
            ),
            'categories', COALESCE(
                (SELECT json_agg(c.category ORDER BY c.category)
                 FROM (SELECT DISTINCT category FROM {DB_SCHEMA}.products) c),
                '[]'::json
            ),
            'total', (SELECT COUNT(*)::int FROM filtered)
        )
    """

    with read_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(query, params + [limit, offset])
            return cur.fetchone()[0]


@router.get("/products")
def list_products(
    category: str = Query("", description="Filter by category"),
    search: str = Query("", description="Search by product name"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    """Browse the product catalog with optional category/search filters in one round-trip."""
    reviews_active = reviews_available()
    loyalty_active = column_exists("customers", "loyalty_points")
    description_active = column_exists("products", "description")
    promo_table = get_promotions_table()

    try:
        return _run_list_products(
            category=category,
            search=search,
            limit=limit,
            offset=offset,
            reviews_active=reviews_active,
            loyalty_active=loyalty_active,
            description_active=description_active,
            promo_table=promo_table,
        )
    except (pg_errors.UndefinedTable, pg_errors.UndefinedColumn) as e:
        logger.warning(f"Optional table/column changed in list_products, refreshing schema: {e}")
        invalidate_cache()
        return _run_list_products(
            category=category,
            search=search,
            limit=limit,
            offset=offset,
            reviews_active=reviews_available(),
            loyalty_active=column_exists("customers", "loyalty_points"),
            description_active=column_exists("products", "description"),
            promo_table=get_promotions_table(),
        )


def _run_get_product(
    product_id: int,
    *,
    reviews_active: bool,
    verified_active: bool,
    loyalty_active: bool,
    description_active: bool,
    promo_table: str | None,
) -> dict | None:
    loyalty_select = ", FLOOR(p.price)::INT AS loyalty_points_earned" if loyalty_active else ""
    description_select = ", p.description" if description_active else ""

    ctes = [
        stock_cte(DB_SCHEMA, include_warehouse=True),
        f"""prod AS (
            SELECT p.id, p.name, p.price::float8 AS price, p.category,
                   COALESCE(st.stock, 0) AS stock,
                   st.warehouse, st.reorder_level
                   {description_select}
                   {loyalty_select}
            FROM {DB_SCHEMA}.products p
            LEFT JOIN stock st ON st.product_id = p.id
            WHERE p.id = %s
        )""",
    ]
    params: list = [product_id]

    if promo_table:
        ctes.append(promos_cte(DB_SCHEMA, promo_table))
        promo_join = "LEFT JOIN promos pr ON pr.product_id = p.id"
        promo_select = ", pr.badge_text, pr.discount_pct, pr.sale_price"
    else:
        promo_join = ""
        promo_select = ""

    if reviews_active:
        verified_json = ", 'verified_purchase', r.verified_purchase" if verified_active else ""
        ctes.append(
            f"""agg AS (
                SELECT COALESCE(ROUND(AVG(rating)::numeric, 1)::float8, 0) AS avg_rating,
                       COUNT(*)::int AS review_count
                FROM {DB_SCHEMA}.reviews
                WHERE product_id = %s
            )"""
        )
        ctes.append(
            f"""revs AS (
                SELECT r.id, r.rating, r.title, r.comment,
                       r.review_date,
                       to_char(r.review_date AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"') AS review_date_iso,
                       c.name AS reviewer
                       {", r.verified_purchase" if verified_active else ""}
                FROM {DB_SCHEMA}.reviews r
                JOIN {DB_SCHEMA}.customers c ON c.id = r.customer_id
                WHERE r.product_id = %s
                ORDER BY r.review_date DESC, r.id DESC
                LIMIT 20
            )"""
        )
        params.extend([product_id, product_id])
        agg_join = "CROSS JOIN agg"
        agg_select = ", agg.avg_rating, agg.review_count"
        reviews_json = f"""COALESCE(
                (SELECT json_agg(
                    json_build_object(
                        'id', r.id,
                        'rating', r.rating,
                        'title', r.title,
                        'comment', r.comment,
                        'review_date', r.review_date_iso,
                        'reviewer', r.reviewer
                        {verified_json}
                    )
                    ORDER BY r.review_date DESC, r.id DESC
                ) FROM revs r),
                '[]'::json
            )"""
    else:
        agg_join = ""
        agg_select = ", 0.0 AS avg_rating, 0 AS review_count"
        reviews_json = "'[]'::json"

    query = f"""
        WITH {", ".join(ctes)}
        SELECT json_build_object(
            'product', (
                SELECT row_to_json(prod_full)
                FROM (
                    SELECT p.* {agg_select} {promo_select}
                    FROM prod p
                    {agg_join}
                    {promo_join}
                ) prod_full
            ),
            'reviews', {reviews_json}
        )
    """

    with read_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(query, params)
            return cur.fetchone()[0]


@router.get("/products/{product_id}")
def get_product(product_id: int):
    """Get full product detail with reviews, rating summary, and promo in one round-trip."""
    reviews_active = reviews_available()
    verified_active = reviews_active and column_exists("reviews", "verified_purchase")
    loyalty_active = column_exists("customers", "loyalty_points")
    description_active = column_exists("products", "description")
    promo_table = get_promotions_table()

    try:
        payload = _run_get_product(
            product_id,
            reviews_active=reviews_active,
            verified_active=verified_active,
            loyalty_active=loyalty_active,
            description_active=description_active,
            promo_table=promo_table,
        )
    except (pg_errors.UndefinedTable, pg_errors.UndefinedColumn) as e:
        logger.warning(f"Optional table/column changed in get_product, refreshing schema: {e}")
        invalidate_cache()
        refreshed_reviews = reviews_available()
        payload = _run_get_product(
            product_id,
            reviews_active=refreshed_reviews,
            verified_active=refreshed_reviews and column_exists("reviews", "verified_purchase"),
            loyalty_active=column_exists("customers", "loyalty_points"),
            description_active=column_exists("products", "description"),
            promo_table=get_promotions_table(),
        )

    if not payload or payload.get("product") is None:
        raise HTTPException(status_code=404, detail="Product not found")

    return payload


@router.post("/products/{product_id}/reviews", status_code=201)
def create_review(product_id: int, review: ReviewIn):
    """Post a review as the demo customer. Responds 201 with the new review id."""
    if not reviews_available():
        raise HTTPException(
            status_code=503,
            detail="Reviews are not available for this database yet.",
        )

    try:
        with pool.connection() as conn:
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute(f"SELECT id FROM {DB_SCHEMA}.products WHERE id = %s", (product_id,))
                    if cur.fetchone() is None:
                        raise HTTPException(status_code=404, detail="Product not found")

                    verified_active = column_exists("reviews", "verified_purchase", conn)
                    if verified_active:
                        verified = _has_purchased(cur, DEMO_CUSTOMER_ID, product_id)
                        cur.execute(
                            f"""
                            INSERT INTO {DB_SCHEMA}.reviews
                                (product_id, customer_id, rating, title, comment, verified_purchase)
                            VALUES (%s, %s, %s, %s, %s, %s)
                            RETURNING id
                            """,
                            (product_id, DEMO_CUSTOMER_ID, review.rating, review.title or None, review.comment, verified),
                        )
                    else:
                        verified = None
                        cur.execute(
                            f"""
                            INSERT INTO {DB_SCHEMA}.reviews (product_id, customer_id, rating, title, comment)
                            VALUES (%s, %s, %s, %s, %s)
                            RETURNING id
                            """,
                            (product_id, DEMO_CUSTOMER_ID, review.rating, review.title or None, review.comment),
                        )
                    review_id = cur.fetchone()[0]
    except HTTPException:
        raise
    except pg_errors.ForeignKeyViolation:
        # The only foreign key left after the product check is the demo customer row.
        raise HTTPException(
            status_code=409,
            detail=f"Demo customer {DEMO_CUSTOMER_ID} does not exist; seed the database.",
        )
    except Exception as e:
        if "does not exist" in str(e):
            invalidate_cache()
            raise HTTPException(status_code=503, detail="Reviews are not available for this database yet.")
        raise

    if verified is not None:
        return {"id": review_id, "verified_purchase": verified}
    return {"id": review_id}


def _run_featured_single_query(
    *,
    reviews_active: bool,
    order_items_active: bool,
    loyalty_active: bool,
    promo_table: str | None,
) -> dict:
    loyalty_select = ", FLOOR(p.price)::INT AS loyalty_points_earned" if loyalty_active else ""

    ctes = [stock_cte(DB_SCHEMA)]

    if promo_table:
        ctes.append(promos_cte(DB_SCHEMA, promo_table))
        promo_join = "LEFT JOIN promos pr ON pr.product_id = p.id"
        promo_select = ", pr.badge_text, pr.discount_pct, pr.sale_price"
        promo_deals_sql = f"""COALESCE((
            SELECT json_agg(t ORDER BY t.discount_pct DESC NULLS LAST, t.id) FROM (
                SELECT p.id, p.name, p.price::float8 AS price, p.category,
                       COALESCE(st.stock, 0) AS stock,
                       st.reorder_level,
                       pr.badge_text, pr.discount_pct, pr.sale_price,
                       0 AS avg_rating, 0 AS review_count
                       {loyalty_select}
                FROM promos pr
                JOIN {DB_SCHEMA}.products p ON p.id = pr.product_id
                LEFT JOIN stock st ON st.product_id = p.id
                ORDER BY pr.discount_pct DESC NULLS LAST, p.id
                LIMIT 8
            ) t
        ), '[]'::json)"""
    else:
        promo_join = ""
        promo_select = ""
        promo_deals_sql = "'[]'::json"

    if reviews_active:
        ctes.append(ratings_cte(DB_SCHEMA))
        ratings_join = "LEFT JOIN ratings rt ON rt.product_id = p.id"
        rating_cols = ", COALESCE(rt.avg_rating, 0) AS avg_rating, COALESCE(rt.review_count, 0) AS review_count"
        top_rated_sql = f"""COALESCE((
            SELECT json_agg(t ORDER BY t.avg_rating DESC, t.review_count DESC, t.id) FROM (
                SELECT p.id, p.name, p.price::float8 AS price, p.category,
                       COALESCE(st.stock, 0) AS stock,
                       st.reorder_level,
                       rt.avg_rating, rt.review_count
                       {loyalty_select}
                       {promo_select}
                FROM ratings rt
                JOIN {DB_SCHEMA}.products p ON p.id = rt.product_id
                LEFT JOIN stock st ON st.product_id = p.id
                {promo_join}
                WHERE rt.review_count >= 2
                ORDER BY rt.avg_rating DESC, rt.review_count DESC, p.id
                LIMIT 8
            ) t
        ), '[]'::json)"""
    else:
        ratings_join = ""
        rating_cols = ", 0 AS avg_rating, 0 AS review_count"
        top_rated_sql = "'[]'::json"

    if order_items_active:
        ctes.append(
            f"""sales AS (
                SELECT oi.product_id, SUM(oi.quantity)::int AS units_sold
                FROM {DB_SCHEMA}.order_items oi
                JOIN {DB_SCHEMA}.orders o ON o.id = oi.order_id
                WHERE o.status <> 'cancelled'
                GROUP BY oi.product_id
            )"""
        )
        best_sellers_sql = f"""COALESCE((
            SELECT json_agg(t ORDER BY t.units_sold DESC, t.id) FROM (
                SELECT p.id, p.name, p.price::float8 AS price, p.category,
                       COALESCE(st.stock, 0) AS stock,
                       st.reorder_level,
                       s.units_sold
                       {rating_cols}
                       {loyalty_select}
                       {promo_select}
                FROM sales s
                JOIN {DB_SCHEMA}.products p ON p.id = s.product_id
                LEFT JOIN stock st ON st.product_id = p.id
                {ratings_join}
                {promo_join}
                ORDER BY s.units_sold DESC, p.id
                LIMIT 8
            ) t
        ), '[]'::json)"""
    else:
        best_sellers_sql = "'[]'::json"

    query = f"""
        WITH {", ".join(ctes)}
        SELECT json_build_object(
            'top_rated', {top_rated_sql},
            'best_sellers', {best_sellers_sql},
            'promo_deals', {promo_deals_sql},
            'total_products', (SELECT COUNT(*)::int FROM {DB_SCHEMA}.products),
            'total_categories', (SELECT COUNT(DISTINCT category)::int FROM {DB_SCHEMA}.products)
        )
    """

    with read_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(query)
            payload = cur.fetchone()[0]

    return {
        "top_rated": payload["top_rated"],
        "best_sellers": payload["best_sellers"],
        "best_sellers_unavailable": not order_items_active,
        "reviews_unavailable": not reviews_active,
        "promo_deals": payload["promo_deals"],
        "total_products": payload["total_products"],
        "total_categories": payload["total_categories"],
    }


@router.get("/featured")
def featured_products():
    """Get top-rated, best-selling, promo deals, and store counts in one round-trip.

    If a cached optional table/column was just dropped or altered, invalidate the schema
    cache and retry with fresh schema detection so only the affected section degrades.
    """
    reviews_active = reviews_available()
    order_items_active = table_exists("order_items") and table_exists("orders")
    loyalty_active = column_exists("customers", "loyalty_points")
    promo_table = get_promotions_table()

    try:
        return _run_featured_single_query(
            reviews_active=reviews_active,
            order_items_active=order_items_active,
            loyalty_active=loyalty_active,
            promo_table=promo_table,
        )
    except (pg_errors.UndefinedTable, pg_errors.UndefinedColumn) as e:
        logger.warning(f"Optional table/column changed during featured_products, refreshing schema: {e}")
        invalidate_cache()
        return _run_featured_single_query(
            reviews_active=reviews_available(),
            order_items_active=table_exists("order_items") and table_exists("orders"),
            loyalty_active=column_exists("customers", "loyalty_points"),
            promo_table=get_promotions_table(),
        )
