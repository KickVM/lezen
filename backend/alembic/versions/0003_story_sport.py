"""Store manual sport classifications per owner and story."""

import sqlalchemy as sa

from alembic import op

revision = "0003_story_sport"
down_revision = "0002_less_reduces"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "reading_story_sport",
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("story_key", sa.String(64), primary_key=True),
        sa.Column("sport", sa.Boolean(), nullable=False),
    )


def downgrade():
    op.drop_table("reading_story_sport")
