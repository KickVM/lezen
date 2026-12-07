"""Widget access tokens: only a SHA-256 hash of the token is stored."""

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, delete
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.core.database import Base, new_id, utcnow


class WidgetToken(Base):
    __tablename__ = "widget_tokens"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(60), default="")
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


def revoke_widget_tokens(db: Session, user_id: str) -> int:
    """Revoke every widget token of an owner (after a password change); returns the count."""
    return db.execute(delete(WidgetToken).where(WidgetToken.user_id == user_id)).rowcount or 0
