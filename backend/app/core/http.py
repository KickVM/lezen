"""Shared router helpers: ownership lookup, commit with conflict handling and auditing."""

from uuid import UUID

from fastapi import Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.security import ensure_origin
from app.core.rate_limit import limit_mutation
from app.users.models import AuditLog

mutations = [Depends(ensure_origin), Depends(limit_mutation)]


def owned(db: Session, model, item_id: UUID | str, user_id: str, *, lock: bool = False):
    key = str(item_id)
    stmt = select(model).where(model.id == key, model.user_id == user_id)
    if lock:
        stmt = stmt.with_for_update()
    row = db.scalar(stmt)
    if row is None:
        raise HTTPException(status_code=404, detail="Dit onderdeel is niet gevonden.")
    return row


def commit(db: Session, conflict_message: str = "Dit onderdeel bestaat al.") -> None:
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail=conflict_message) from None


def audit(db: Session, user_id: str, action: str, target_id: str | None = None) -> None:
    db.add(AuditLog(user_id=user_id, action=action[:80], target_id=target_id))
