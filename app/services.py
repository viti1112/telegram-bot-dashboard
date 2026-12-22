"""CRM operations shared by several routes."""

from __future__ import annotations

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from fastapi import HTTPException, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.forms import ContactForm, ContactRequest
from app.models import Activity, Contact, User
from app.security import hash_password

SEARCHABLE_FIELDS = ("name", "company", "email", "phone", "telegram_username", "tags")


def today(request: Request) -> date:
    timezone = ZoneInfo(request.app.state.settings.display_timezone)
    return datetime.now(timezone).date()


def get_or_404(db: Session, model, record_id: int):
    record = db.get(model, record_id) if 0 < record_id < 2**31 else None
    if record is None:
        raise HTTPException(status_code=404, detail="Not found")
    return record


def references_exist(db: Session, pairs: list[tuple[type, int | None]]) -> bool:
    return all(
        record_id is None
        or (0 < record_id < 2**31 and db.get(model, record_id) is not None)
        for model, record_id in pairs
    )


def active_users(db: Session) -> list[User]:
    return list(db.scalars(select(User).where(User.is_active).order_by(User.name)))


def owner_choices(db: Session, current: User | None) -> list[User]:
    """Active members, plus the current owner so saving does not unassign them."""
    users = active_users(db)
    if current is not None and not current.is_active:
        users.append(current)
    return users


def apply_contact(contact: Contact, form: ContactForm) -> None:
    values = form.model_dump(include=set(ContactForm.model_fields))
    for field, value in values.items():
        setattr(contact, field, value)
    contact.search_text = " ".join(
        values[field] for field in SEARCHABLE_FIELDS
    ).casefold()


def _find_contact(db: Session, request: ContactRequest) -> Contact | None:
    for column, value in (
        (Contact.telegram_username, request.telegram_username),
        (Contact.email, request.email),
    ):
        if value:
            found = db.scalar(select(Contact).where(column == value).limit(1))
            if found is not None:
                return found
    return None


def record_lead(
    db: Session, request: ContactRequest, source: str, external_id: str | None = None
) -> None:
    """Store a request once; known people get a history entry, not a duplicate."""
    if external_id and db.scalar(
        select(Activity.id).where(Activity.external_id == external_id)
    ):
        return
    contact = _find_contact(db, request)
    if contact is None:
        # Public input never picks an owner, tags or a status.
        contact = Contact(source=source, consent_at=datetime.now(UTC))
        apply_contact(
            contact,
            ContactForm(
                name=request.name,
                company=request.company,
                email=request.email,
                phone=request.phone,
                telegram_username=request.telegram_username,
            ),
        )
        db.add(contact)
        db.flush()
    telegram = request.telegram_username
    details = [
        request.name,
        request.company,
        request.email,
        request.phone,
        f"@{telegram}" if telegram else "",
        request.message,
    ]
    db.add(
        Activity(
            contact_id=contact.id,
            kind="message",
            body=f"[{source}, не подтверждено / unverified]\n"
            + "\n".join(value for value in details if value),
            external_id=external_id,
        )
    )
    try:
        db.commit()
    except IntegrityError:
        # A concurrent retry stored the same lead first.
        db.rollback()


def ensure_admin(session_factory, username: str, password: str) -> None:
    """Create the first administrator from the environment on an empty database."""
    with session_factory() as db:
        if db.scalar(select(User.id).limit(1)):
            return
        db.add(
            User(
                username=username,
                name=username,
                password_hash=hash_password(password),
                role="admin",
            )
        )
        db.commit()
