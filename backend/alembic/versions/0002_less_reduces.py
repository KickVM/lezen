"""Use explicit ranking preferences for existing 'Minder hiervan' actions."""

import sqlalchemy as sa

from alembic import op

revision = "0002_less_reduces"
down_revision = "0001_initial"
branch_labels = None
depends_on = None

profiles = sa.table(
    "reading_profiles",
    sa.column("user_id", sa.String),
    sa.column("weights", sa.JSON),
    sa.column("version", sa.Integer),
)
articles = sa.table(
    "reading_articles",
    sa.column("id", sa.String),
    sa.column("hidden_at", sa.DateTime(timezone=True)),
    sa.column("version", sa.Integer),
)


def upgrade():
    db = op.get_bind()
    # The first logged hide action after hidden_at identifies why this story was hidden.
    # It can be logged on a different newspaper's article from the same story.
    hidden = db.execute(sa.text("""
        SELECT article.id, article.user_id, article.story_key
        FROM reading_articles AS article
        WHERE article.hidden_at IS NOT NULL
          AND 'reading.article_less' = (
              SELECT event.action
              FROM audit_logs AS event
              JOIN reading_articles AS target ON target.id = event.target_id
              WHERE event.user_id = article.user_id
                AND target.user_id = article.user_id
                AND target.story_key = article.story_key
                AND event.created_at >= article.hidden_at
                AND event.action IN ('reading.article_less', 'reading.article_hide')
              ORDER BY event.created_at, event.id
              LIMIT 1
          )
    """)).all()
    restored = {}
    for row in hidden:
        restored.setdefault(row.user_id, {})[f"less:story:{row.story_key}"] = -1.5

    for row in db.execute(sa.select(profiles.c.user_id, profiles.c.weights)).all():
        old = row.weights or {}
        weights = {
            f"less:{key}" if weight < 0 else key: weight for key, weight in old.items()
        } | restored.get(row.user_id, {})
        if weights != old:
            db.execute(
                profiles.update().where(profiles.c.user_id == row.user_id)
                .values(weights=weights, version=profiles.c.version + 1)
            )
    if hidden:
        db.execute(
            articles.update().where(articles.c.id == sa.bindparam("article_id"))
            .values(hidden_at=None, version=articles.c.version + 1),
            [{"article_id": row.id} for row in hidden],
        )


def downgrade():
    # Preserve source, section and topic weights for the old scorer. Visibility is kept.
    db = op.get_bind()
    for row in db.execute(sa.select(profiles.c.user_id, profiles.c.weights)).all():
        current = row.weights or {}
        weights = {
            key.removeprefix("less:"): weight
            for key, weight in current.items()
            if not key.startswith("less:story:")
        }
        if weights != current:
            db.execute(
                profiles.update().where(profiles.c.user_id == row.user_id)
                .values(weights=weights, version=profiles.c.version + 1)
            )
