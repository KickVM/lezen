"""API routes for managing read-only IMAP mailboxes for newsletters."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import EmailStr, Field, SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.security import current_user, ensure_origin
from app.core.database import aware, get_db, utcnow
from app.core.http import audit, commit, mutations, owned
from app.core.schemas import InputModel
from app.mail import imap
from app.mail.models import MailAccount
from app.reading.security import SealError, configured, seal, unseal
from app.users.models import User

router = APIRouter(prefix="/mail", tags=["mail"])


def password_context(account_id: str) -> str:
    return f"mail:{account_id}:password"


class MailAccountCreate(InputModel):
    name: str = Field(min_length=1, max_length=120)
    email: EmailStr
    imap_host: str = Field(min_length=3, max_length=253)
    imap_port: int = Field(default=993, ge=1, le=65535)
    username: str = Field(min_length=1, max_length=254)
    password: SecretStr = Field(min_length=1, max_length=500)
    folder: str = Field(default="INBOX", min_length=1, max_length=120)
    use_ssl: bool = True


def account_output(row: MailAccount) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "email": row.email,
        "provider": row.provider,
        "imap_host": row.imap_host,
        "imap_port": row.imap_port,
        "username": row.username,
        "folder": row.folder,
        "use_ssl": row.use_ssl,
        "status": row.status,
        "last_error": imap.explain(row.last_error),
        "last_checked_at": aware(row.last_checked_at) if row.last_checked_at else None,
    }


def unseal_password(account: MailAccount) -> str:
    try:
        data = unseal(account.password_ciphertext, account.user_id, password_context(account.id))
    except SealError as exc:
        raise imap.MailError(exc.code) from None
    value = data.get("password") if isinstance(data, dict) else None
    if not isinstance(value, str) or not value:
        raise imap.MailError("unreadable")
    return value


@router.get("/accounts")
def list_accounts(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.scalars(
        select(MailAccount)
        .where(MailAccount.user_id == user.id)
        .order_by(MailAccount.created_at, MailAccount.id)
    ).all()
    return {"accounts": [account_output(row) for row in rows]}


@router.post("/accounts", status_code=201, dependencies=mutations)
def create_account(
    body: MailAccountCreate,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    if not configured():
        raise HTTPException(status_code=503, detail=imap.explain("configuration"))
    try:
        host = imap.check_imap_host(body.imap_host, body.imap_port)
    except imap.MailError as exc:
        raise HTTPException(status_code=422, detail=imap.explain(exc.code)) from None

    row = MailAccount(
        user_id=user.id,
        name=body.name.strip(),
        email=body.email.strip().lower(),
        provider="imap",
        imap_host=host,
        imap_port=body.imap_port,
        username=body.username.strip(),
        password_ciphertext="",
        folder=body.folder.strip() or "INBOX",
        use_ssl=body.use_ssl,
        status="new",
    )
    db.add(row)
    db.flush()
    try:
        row.password_ciphertext = seal(
            {"password": body.password.get_secret_value()},
            user.id,
            password_context(row.id),
        )
    except SealError:
        db.rollback()
        raise HTTPException(status_code=503, detail=imap.explain("configuration")) from None
    audit(db, user.id, "mail.account_added", row.id)
    commit(db)
    return account_output(row)


@router.post("/accounts/{account_id}/test", dependencies=[Depends(ensure_origin)])
def test_account(
    account_id: UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    row = owned(db, MailAccount, account_id, user.id)
    try:
        password = unseal_password(row)
        host, port, username, folder, use_ssl = (
            row.imap_host,
            row.imap_port,
            row.username,
            row.folder,
            row.use_ssl,
        )
        db.rollback()
        imap.test_connection(
            host=host,
            port=port,
            username=username,
            password=password,
            folder=folder,
            use_ssl=use_ssl,
        )
        error_code = None
    except imap.MailError as exc:
        error_code = exc.code

    row = owned(db, MailAccount, account_id, user.id, lock=True)
    now = utcnow()
    row.last_checked_at = now
    row.updated_at = now
    if error_code is None:
        row.status = "ok"
        row.last_error = None
    else:
        row.status = "failed"
        row.last_error = error_code[:24]
    audit(db, user.id, "mail.account_tested", row.id)
    commit(db)
    return account_output(row)


@router.delete("/accounts/{account_id}", status_code=204, dependencies=mutations)
def delete_account(
    account_id: UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    row = owned(db, MailAccount, account_id, user.id, lock=True)
    audit(db, user.id, "mail.account_removed", row.id)
    db.delete(row)
    commit(db)
