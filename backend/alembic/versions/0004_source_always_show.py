"""Let the owner always show a source in Voor jou ("Altijd tonen")."""

import sqlalchemy as sa

from alembic import op

revision = "0004_source_always_show"
down_revision = "0003_story_sport"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "reading_sources",
        sa.Column("always_show", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade():
    op.drop_column("reading_sources", "always_show")
