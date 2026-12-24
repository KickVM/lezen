"""Coarse device label and login method per session, for "Ingelogde apparaten"."""

import sqlalchemy as sa

from alembic import op

revision = "0006_session_device"
down_revision = "0005_widget_tokens"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("user_sessions", sa.Column("device", sa.String(60), nullable=True))
    op.add_column("user_sessions", sa.Column("method", sa.String(12), nullable=True))


def downgrade():
    op.drop_column("user_sessions", "method")
    op.drop_column("user_sessions", "device")
