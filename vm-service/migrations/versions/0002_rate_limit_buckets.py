"""Add rate limit buckets table"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0002_rate_limit_buckets"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    if inspect(bind).has_table("rate_limit_buckets"):
        return
    op.create_table(
        "rate_limit_buckets",
        sa.Column("bucket_key", sa.String(length=255), primary_key=True),
        sa.Column("window_start", sa.BigInteger(), nullable=False),
        sa.Column("count", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade():
    op.drop_table("rate_limit_buckets")
