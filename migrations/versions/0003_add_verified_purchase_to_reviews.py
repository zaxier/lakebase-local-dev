"""Add verified_purchase flag to shopper reviews.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-09
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "ecommerce"


def upgrade() -> None:
    op.execute(
        f'ALTER TABLE "{SCHEMA}".reviews ADD COLUMN IF NOT EXISTS verified_purchase BOOLEAN'
    )
    op.execute(
        f"""
        UPDATE "{SCHEMA}".reviews r
        SET verified_purchase = EXISTS (
            SELECT 1
            FROM "{SCHEMA}".orders o
            LEFT JOIN "{SCHEMA}".order_items oi ON oi.order_id = o.id
            WHERE o.customer_id = r.customer_id
              AND o.status <> 'cancelled'
              AND (o.product_id = r.product_id OR oi.product_id = r.product_id)
        )
        WHERE r.verified_purchase IS NULL
        """
    )
    op.execute(
        f'ALTER TABLE "{SCHEMA}".reviews ALTER COLUMN verified_purchase SET DEFAULT FALSE'
    )
    op.execute(
        f'ALTER TABLE "{SCHEMA}".reviews ALTER COLUMN verified_purchase SET NOT NULL'
    )


def downgrade() -> None:
    op.execute(
        f'ALTER TABLE "{SCHEMA}".reviews DROP COLUMN IF EXISTS verified_purchase'
    )
