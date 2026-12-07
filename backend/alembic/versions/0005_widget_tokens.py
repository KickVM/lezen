"""Read-only access tokens for the homescreen widget (only the SHA-256 hash is stored)."""

import sqlalchemy as sa

from alembic import op

revision = "0005_widget_tokens"
down_revision = "0004_source_always_show"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "widget_tokens",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("name", sa.String(60), nullable=False, server_default=""),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_widget_tokens_user_id", "widget_tokens", ["user_id"])
    op.create_index("ix_widget_tokens_token_hash", "widget_tokens", ["token_hash"], unique=True)


def downgrade():
    op.drop_index("ix_widget_tokens_token_hash", table_name="widget_tokens")
    op.drop_index("ix_widget_tokens_user_id", table_name="widget_tokens")
    op.drop_table("widget_tokens")
