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
        f'ALTER TABLE "{SCHEMA}".reviews ADD COLUMN verified_purchase BOOLEAN NOT NULL'
    )


def downgrade() -> None:
    op.execute(
        f'ALTER TABLE "{SCHEMA}".reviews DROP COLUMN IF EXISTS verified_purchase'
    )
