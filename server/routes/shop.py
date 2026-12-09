from fastapi import APIRouter, Query, HTTPException
from psycopg import errors as pg_errors
from pydantic import BaseModel, ConfigDict, Field

from server.db import pool, DB_SCHEMA
from server.routes.cart import DEMO_CUSTOMER_ID
from server.schema_detector import (
    table_exists,
    column_exists,
    get_promotions_table,
    invalidate_cache,
    reviews_available,
)

router = APIRouter(prefix="/shop")


class ReviewIn(BaseModel):
    """A shopper review. Surrounding whitespace is stripped before the length checks."""

    model_config = ConfigDict(str_strip_whitespace=True)

    rating: int = Field(ge=1, le=5)
    title: str | None = Field(default=None, max_length=120)
    comment: str = Field(min_length=1, max_length=2000)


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

    if reviews_active:
        ratings_cte = f""",
            ratings AS (
                SELECT product_id,
                       ROUND(AVG(rating)::numeric, 1)::float8 AS avg_rating,
                       COUNT(*)::int AS review_count
                FROM {DB_SCHEMA}.reviews
                GROUP BY product_id
            )"""
        ratings_join = "LEFT JOIN ratings rt ON rt.product_id = p.id"
        review_select = ", COALESCE(rt.avg_rating, 0) AS avg_rating, COALESCE(rt.review_count, 0) AS review_count"
    else:
        ratings_cte = ""
        ratings_join = ""
        review_select = ", 0 AS avg_rating, 0 AS review_count"

    if promo_table:
        promos_cte = f""",
            promos AS (
                SELECT DISTINCT ON (product_id)
                       product_id, badge_text, discount_pct::float8 AS discount_pct,
                       sale_price::float8 AS sale_price
                FROM {DB_SCHEMA}.{promo_table}
                WHERE is_active = true
                ORDER BY product_id, discount_pct DESC
            )"""
        promos_join = "LEFT JOIN promos pr ON pr.product_id = p.id"
        promo_select = ", pr.badge_text, pr.discount_pct, pr.sale_price"
    else:
        promos_cte = ""
        promos_join = ""
        promo_select = ""

    query = f"""
        WITH stock AS (
            SELECT product_id,
                   SUM(quantity)::int AS stock,
                   MIN(reorder_level)::int AS reorder_level
            FROM {DB_SCHEMA}.inventory
            GROUP BY product_id
        ){ratings_cte}{promos_cte},
        filtered AS (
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
        )
        SELECT json_build_object(
            'products', COALESCE(
                (SELECT json_agg(t) FROM (SELECT * FROM filtered ORDER BY id LIMIT %s OFFSET %s) t),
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

    with pool.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(query, params + [limit, offset])
            payload = cur.fetchone()[0]

    return payload


@router.get("/products/{product_id}")
def get_product(product_id: int):
    """Get full product detail with reviews, rating summary, and promo in one round-trip."""
    reviews_active = reviews_available()
    loyalty_active = column_exists("customers", "loyalty_points")
    description_active = column_exists("products", "description")
    promo_table = get_promotions_table()

    loyalty_select = ", FLOOR(p.price)::INT AS loyalty_points_earned" if loyalty_active else ""
    description_select = ", p.description" if description_active else ""

    if promo_table:
        promo_cte = f""",
            promo AS (
                SELECT product_id, badge_text, discount_pct::float8 AS discount_pct,
                       sale_price::float8 AS sale_price
                FROM {DB_SCHEMA}.{promo_table}
                WHERE is_active = true AND product_id = %s
                ORDER BY discount_pct DESC
                LIMIT 1
            )"""
        promo_join = "LEFT JOIN promo pr ON pr.product_id = p.id"
        promo_select = ", pr.badge_text, pr.discount_pct, pr.sale_price"
        promo_params = [product_id]
    else:
        promo_cte = ""
        promo_join = ""
        promo_select = ""
        promo_params = []

    if reviews_active:
        reviews_cte = f""",
            agg AS (
                SELECT COALESCE(ROUND(AVG(rating)::numeric, 1)::float8, 0) AS avg_rating,
                       COUNT(*)::int AS review_count
                FROM {DB_SCHEMA}.reviews
                WHERE product_id = %s
            ),
            revs AS (
                SELECT r.id, r.rating, r.title, r.comment,
                       r.review_date::text AS review_date,
                       c.name AS reviewer
                FROM {DB_SCHEMA}.reviews r
                JOIN {DB_SCHEMA}.customers c ON c.id = r.customer_id
                WHERE r.product_id = %s
                ORDER BY r.review_date DESC, r.id DESC
                LIMIT 20
            )"""
        agg_join = "CROSS JOIN agg"
        agg_select = ", agg.avg_rating, agg.review_count"
        reviews_json = """COALESCE(
                (SELECT json_agg(json_build_object(
                    'id', r.id,
                    'rating', r.rating,
                    'title', r.title,
                    'comment', r.comment,
                    'review_date', r.review_date,
                    'reviewer', r.reviewer
                )) FROM revs r),
                '[]'::json
            )"""
        review_params = [product_id, product_id]
    else:
        reviews_cte = ""
        agg_join = ""
        agg_select = ", 0.0 AS avg_rating, 0 AS review_count"
        reviews_json = "'[]'::json"
        review_params = []

    query = f"""
        WITH prod AS (
            SELECT p.id, p.name, p.price::float8 AS price, p.category,
                   COALESCE(i.quantity, 0) AS stock,
                   i.warehouse, i.reorder_level
                   {description_select}
                   {loyalty_select}
            FROM {DB_SCHEMA}.products p
            LEFT JOIN {DB_SCHEMA}.inventory i ON i.product_id = p.id
            WHERE p.id = %s
        ){promo_cte}{reviews_cte}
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

    with pool.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(query, [product_id] + promo_params + review_params)
            payload = cur.fetchone()[0]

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
            with conn.cursor() as cur:
                cur.execute(f"SELECT id FROM {DB_SCHEMA}.products WHERE id = %s", (product_id,))
                if cur.fetchone() is None:
                    raise HTTPException(status_code=404, detail="Product not found")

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

    return {"id": review_id}


@router.get("/featured")
def featured_products():
    """Get top-rated, best-selling, promo deals, and store counts in one round-trip."""
    reviews_active = reviews_available()
    order_items_active = table_exists("order_items") and table_exists("orders")
    loyalty_active = column_exists("customers", "loyalty_points")
    promo_table = get_promotions_table()

    loyalty_select = ", FLOOR(p.price)::INT AS loyalty_points_earned" if loyalty_active else ""

    ctes = [
        f"""stock AS (
            SELECT product_id, SUM(quantity)::int AS stock, MIN(reorder_level)::int AS reorder_level
            FROM {DB_SCHEMA}.inventory
            GROUP BY product_id
        )"""
    ]

    if promo_table:
        ctes.append(
            f"""promos AS (
                SELECT DISTINCT ON (product_id)
                       product_id, badge_text, discount_pct::float8 AS discount_pct,
                       sale_price::float8 AS sale_price
                FROM {DB_SCHEMA}.{promo_table}
                WHERE is_active = true
                ORDER BY product_id, discount_pct DESC
            )"""
        )
        promo_join = "LEFT JOIN promos pr ON pr.product_id = p.id"
        promo_select = ", pr.badge_text, pr.discount_pct, pr.sale_price"
        promo_deals_sql = f"""COALESCE((
            SELECT json_agg(t) FROM (
                SELECT p.id, p.name, p.price::float8 AS price, p.category,
                       COALESCE(st.stock, 0) AS stock,
                       st.reorder_level,
                       pr.badge_text, pr.discount_pct, pr.sale_price,
                       0 AS avg_rating, 0 AS review_count
                       {loyalty_select}
                FROM promos pr
                JOIN {DB_SCHEMA}.products p ON p.id = pr.product_id
                LEFT JOIN stock st ON st.product_id = p.id
                ORDER BY pr.discount_pct DESC
                LIMIT 8
            ) t
        ), '[]'::json)"""
    else:
        promo_join = ""
        promo_select = ""
        promo_deals_sql = "'[]'::json"

    if reviews_active:
        ctes.append(
            f"""ratings AS (
                SELECT product_id,
                       ROUND(AVG(rating)::numeric, 1)::float8 AS avg_rating,
                       COUNT(*)::int AS review_count
                FROM {DB_SCHEMA}.reviews
                GROUP BY product_id
            )"""
        )
        ratings_join = "LEFT JOIN ratings rt ON rt.product_id = p.id"
        rating_cols = ", COALESCE(rt.avg_rating, 0) AS avg_rating, COALESCE(rt.review_count, 0) AS review_count"
        top_rated_sql = f"""COALESCE((
            SELECT json_agg(t) FROM (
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
                ORDER BY rt.avg_rating DESC, rt.review_count DESC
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
            SELECT json_agg(t) FROM (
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

    try:
        with pool.connection() as conn:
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
    except Exception:
        invalidate_cache()
        with pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"SELECT COUNT(*)::int, COUNT(DISTINCT category)::int FROM {DB_SCHEMA}.products"
                )
                total_products, total_categories = cur.fetchone()
        return {
            "top_rated": [],
            "best_sellers": [],
            "best_sellers_unavailable": True,
            "reviews_unavailable": not reviews_active,
            "promo_deals": [],
            "total_products": total_products,
            "total_categories": total_categories,
        }
