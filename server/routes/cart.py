import logging
from fastapi import APIRouter, HTTPException
from psycopg import errors as pg_errors
from pydantic import BaseModel
from server.db import DB_SCHEMA, read_connection
from server.schema_detector import column_exists, get_promotions_table, invalidate_cache, table_exists
from server.sql_helpers import promos_cte, stock_cte

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/cart")

# In-memory cart store keyed by customer_id.
_carts: dict[int, dict[int, int]] = {}

DEMO_CUSTOMER_ID = 1  # Alice Smith


class CartItem(BaseModel):
    product_id: int
    quantity: int = 1


def _fetch_cart_products(product_ids: list[int], promo_table: str | None) -> list[dict]:
    placeholders = ",".join(["%s"] * len(product_ids))
    ctes = [stock_cte(DB_SCHEMA)]
    if promo_table:
        ctes.append(promos_cte(DB_SCHEMA, promo_table))
        promo_join = "LEFT JOIN promos pr ON pr.product_id = p.id"
        promo_select = ", pr.sale_price, pr.badge_text, pr.discount_pct"
    else:
        promo_join = ""
        promo_select = ""

    query = f"""
        WITH {", ".join(ctes)}
        SELECT p.id, p.name, p.price, p.category,
               COALESCE(st.stock, 0) AS stock,
               st.reorder_level
               {promo_select}
        FROM {DB_SCHEMA}.products p
        LEFT JOIN stock st ON st.product_id = p.id
        {promo_join}
        WHERE p.id IN ({placeholders})
    """
    with read_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(query, product_ids)
            cols = [d.name for d in cur.description]
            return [dict(zip(cols, r)) for r in cur.fetchall()]


@router.get("")
def get_cart():
    """Get the current shopping cart with product details and stock checks."""
    loyalty_active = column_exists("customers", "loyalty_points")
    cart = _carts.get(DEMO_CUSTOMER_ID, {})
    if not cart:
        return {"items": [], "subtotal": 0, "item_count": 0}

    product_ids = list(cart.keys())
    promo_table = get_promotions_table()
    try:
        rows = _fetch_cart_products(product_ids, promo_table)
    except (pg_errors.UndefinedTable, pg_errors.UndefinedColumn):
        if not promo_table:
            raise
        invalidate_cache()
        rows = _fetch_cart_products(product_ids, None)

    products_map = {r["id"]: r for r in rows}

    items = []
    subtotal = 0
    total_points_earned = 0
    for pid, qty in cart.items():
        product = products_map.get(pid)
        if not product:
            continue
        sale_price = product.get("sale_price")
        effective_price = float(sale_price) if sale_price is not None else float(product["price"])
        line_total = effective_price * qty
        subtotal += line_total
        item = {
            "id": product["id"],
            "name": product["name"],
            "price": product["price"],
            "category": product["category"],
            "stock": product["stock"],
            "reorder_level": product["reorder_level"],
            "cart_quantity": qty,
            "line_total": round(line_total, 2),
            "in_stock": product["stock"] >= qty,
        }
        if product.get("badge_text") is not None or product.get("discount_pct") is not None:
            item["sale_price"] = sale_price
            item["badge_text"] = product.get("badge_text")
            item["discount_pct"] = product.get("discount_pct")
        if loyalty_active:
            pts = int(effective_price) * qty
            item["loyalty_points_earned"] = pts
            total_points_earned += pts
        items.append(item)

    result = {
        "items": items,
        "subtotal": round(subtotal, 2),
        "item_count": sum(cart.values()),
    }

    if loyalty_active:
        result["total_points_earned"] = total_points_earned
        # Include loyalty tier for discount hints
        if table_exists("loyalty_members"):
            try:
                with read_connection() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            f"""
                            SELECT lm.tier FROM {DB_SCHEMA}.loyalty_members lm
                            JOIN {DB_SCHEMA}.customers c ON c.email = lm.email
                            WHERE c.id = %s
                            """,
                            (DEMO_CUSTOMER_ID,),
                        )
                        row = cur.fetchone()
                        if row:
                            result["loyalty_tier"] = row[0]
            except Exception:
                pass

    return result


@router.post("/add")
def add_to_cart(item: CartItem):
    """Add a product to the cart."""
    if item.quantity < 1:
        raise HTTPException(status_code=400, detail="Quantity must be at least 1")

    with read_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                WITH {stock_cte(DB_SCHEMA)}
                SELECT p.id, p.name, COALESCE(st.stock, 0) AS stock
                FROM {DB_SCHEMA}.products p
                LEFT JOIN stock st ON st.product_id = p.id
                WHERE p.id = %s
                """,
                (item.product_id,),
            )
            row = cur.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Product not found")

    cart = _carts.setdefault(DEMO_CUSTOMER_ID, {})
    current_qty = cart.get(item.product_id, 0)
    cart[item.product_id] = current_qty + item.quantity

    return {"message": f"Added {item.quantity}x {row[1]} to cart", "cart_quantity": cart[item.product_id]}


@router.post("/update")
def update_cart_item(item: CartItem):
    """Update quantity of a cart item. Set quantity=0 to remove."""
    cart = _carts.get(DEMO_CUSTOMER_ID, {})
    if item.product_id not in cart:
        raise HTTPException(status_code=404, detail="Item not in cart")

    if item.quantity <= 0:
        del cart[item.product_id]
        return {"message": "Item removed from cart"}
    else:
        cart[item.product_id] = item.quantity
        return {"message": "Cart updated", "cart_quantity": item.quantity}


@router.post("/clear")
def clear_cart():
    """Clear the entire cart."""
    _carts[DEMO_CUSTOMER_ID] = {}
    return {"message": "Cart cleared"}
