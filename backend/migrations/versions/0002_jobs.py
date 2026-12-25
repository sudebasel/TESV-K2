"""jobs tablosu (iş geçmişi)

Revision ID: 0002
Revises: 0001
"""
import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # if_not_exists: tablo ilk kullanımda uygulama tarafından zaten oluşturulmuş olabilir
    op.create_table(
        "jobs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("task", sa.String(20), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("scholar_id", sa.String(80)),
        sa.Column("author_name", sa.Text),
        sa.Column("data_year", sa.Integer),
        sa.Column("state", sa.String(20), nullable=False),
        sa.Column("progress", sa.Integer, nullable=False),
        sa.Column("message", sa.Text),
        sa.Column("error_code", sa.String(40)),
        sa.Column("result", sa.JSON),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        if_not_exists=True,
    )
    for column in ("task", "scholar_id", "created_at"):
        op.create_index(f"ix_jobs_{column}", "jobs", [column], if_not_exists=True)


def downgrade() -> None:
    op.drop_table("jobs")
