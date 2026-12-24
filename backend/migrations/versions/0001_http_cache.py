"""http_cache tablosu

Revision ID: 0001
Revises:
"""
import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    # if_not_exists: tablo, services/cache.py tarafından ilk kullanımda zaten oluşturulmuş olabilir
    op.create_table(
        "http_cache",
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column("url", sa.Text, nullable=False),
        sa.Column("body", sa.Text, nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        if_not_exists=True,
    )
    op.create_index("ix_http_cache_fetched_at", "http_cache", ["fetched_at"], if_not_exists=True)


def downgrade() -> None:
    op.drop_table("http_cache")
