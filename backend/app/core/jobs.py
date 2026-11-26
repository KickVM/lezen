"""Job run tracking for scheduled runs and manual refreshes."""

from contextlib import contextmanager
from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, SessionLocal, new_id, utcnow


class JobRun(Base):
    __tablename__ = "job_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    job_name: Mapped[str] = mapped_column(String(60), index=True)
    trigger: Mapped[str] = mapped_column(String(24))
    user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    status: Mapped[str] = mapped_column(String(16), default="running")
    summary: Mapped[dict] = mapped_column(JSON, default=dict)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


@contextmanager
def recorded(job_name: str, trigger: str, user_id: str | None = None):
    run_info: dict = {"summary": {}}
    run_id = new_id()
    started = utcnow()
    status = "ok"
    try:
        yield run_info
    except Exception:
        status = "error"
        raise
    finally:
        try:
            with SessionLocal() as db:
                db.add(
                    JobRun(
                        id=run_id,
                        job_name=job_name[:60],
                        trigger=trigger[:24],
                        user_id=user_id,
                        status=status,
                        summary=run_info.get("summary") or {},
                        started_at=started,
                        finished_at=utcnow(),
                    )
                )
                db.commit()
        except Exception:
            pass
