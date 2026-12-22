from __future__ import annotations

import csv
import io

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse, Response
from pydantic import ValidationError
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, selectinload
from starlette.datastructures import FormData

from app.forms import ACTIVITY_KINDS, STATUSES, ActivityForm, ContactForm, clean_text
from app.models import Activity, Contact, Deal, Task, User
from app.services import apply_contact, get_or_404, owner_choices, references_exist
from app.web import checked_form, current_user, get_db, render, require_admin

PAGE_SIZE = 50
CSV_FIELDS = (
    "name",
    "company",
    "email",
    "phone",
    "telegram_username",
    "tags",
    "status",
    "source",
    "created_at",
)


def _filtered(q: str, status: str):
    query = select(Contact)
    if q.strip():
        query = query.where(
            Contact.search_text.contains(q.strip().casefold(), autoescape=True)
        )
    if status in STATUSES:
        query = query.where(Contact.status == status)
    return query


def _csv_cell(value: object) -> str:
    """Stop spreadsheet programs from running cell text as a formula."""
    text = "" if value is None else str(value)
    return f"'{text}" if text.startswith(("=", "+", "-", "@", "\t", "\r")) else text


def _detail(
    request: Request,
    db: Session,
    user: User,
    contact: Contact,
    *,
    error: str | None = None,
):
    activities = db.scalars(
        select(Activity)
        .options(selectinload(Activity.author))
        .where(Activity.contact_id == contact.id)
        .order_by(Activity.id.desc())
        .limit(200)
    ).all()
    context = {
        "contact": contact,
        "activities": activities,
        "deals": db.scalars(select(Deal).where(Deal.contact_id == contact.id)).all(),
        "users": owner_choices(db, contact.owner),
        "statuses": STATUSES,
        "kinds": ACTIVITY_KINDS,
        "error": error,
    }
    return render(
        request,
        "app/contact.html",
        context,
        user=user,
        status_code=400 if error else 200,
    )


def _valid_contact(db: Session, form: FormData) -> ContactForm | None:
    try:
        data = ContactForm.model_validate(dict(form))
    except ValidationError:
        return None
    return data if references_exist(db, [(User, data.owner_id)]) else None


def create_router() -> APIRouter:
    router = APIRouter(prefix="/app")

    @router.get("/contacts")
    def contact_list(
        request: Request,
        q: str = "",
        status: str = "",
        page: int = 1,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ):
        q = clean_text(q)[:100]
        query = _filtered(q, status)
        total = db.scalar(select(func.count()).select_from(query.subquery()))
        pages = max(1, -(-total // PAGE_SIZE))
        page = min(max(page, 1), pages)
        contacts = db.scalars(
            query.order_by(Contact.created_at.desc(), Contact.id.desc())
            .limit(PAGE_SIZE)
            .offset((page - 1) * PAGE_SIZE)
        ).all()
        context = {
            "contacts": contacts,
            "q": q,
            "status": status,
            "statuses": STATUSES,
            "page": page,
            "pages": pages,
            "total": total,
        }
        return render(request, "app/contacts.html", context, user=user)

    @router.get("/contacts.csv")
    def export(user: User = Depends(current_user), db: Session = Depends(get_db)):
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(CSV_FIELDS)
        for contact in db.scalars(select(Contact).order_by(Contact.id)):
            writer.writerow(_csv_cell(getattr(contact, f)) for f in CSV_FIELDS)
        return Response(
            "\ufeff" + buffer.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="contacts.csv"'},
        )

    @router.post("/contacts")
    def create(
        request: Request,
        user: User = Depends(current_user),
        form: FormData = Depends(checked_form),
        db: Session = Depends(get_db),
    ):
        data = _valid_contact(db, form)
        if data is None:
            context = {"contacts": [], "statuses": STATUSES, "error": "error.invalid"}
            context |= {"q": "", "status": "", "page": 1, "pages": 1, "total": 0}
            return render(
                request, "app/contacts.html", context, user=user, status_code=400
            )
        contact = Contact(source="manual")
        apply_contact(contact, data)
        contact.owner_id = contact.owner_id or user.id
        db.add(contact)
        db.commit()
        return RedirectResponse(f"/app/contacts/{contact.id}", status_code=303)

    @router.get("/contacts/{contact_id}")
    def detail(
        request: Request,
        contact_id: int,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ):
        return _detail(request, db, user, get_or_404(db, Contact, contact_id))

    @router.post("/contacts/{contact_id}")
    def update(
        request: Request,
        contact_id: int,
        user: User = Depends(current_user),
        form: FormData = Depends(checked_form),
        db: Session = Depends(get_db),
    ):
        contact = get_or_404(db, Contact, contact_id)
        data = _valid_contact(db, form)
        if data is None:
            return _detail(request, db, user, contact, error="error.invalid")
        apply_contact(contact, data)
        db.commit()
        return RedirectResponse(f"/app/contacts/{contact_id}", status_code=303)

    @router.post("/contacts/{contact_id}/notes")
    def add_note(
        request: Request,
        contact_id: int,
        user: User = Depends(current_user),
        form: FormData = Depends(checked_form),
        db: Session = Depends(get_db),
    ):
        contact = get_or_404(db, Contact, contact_id)
        try:
            note = ActivityForm.model_validate(dict(form))
        except ValidationError:
            return _detail(request, db, user, contact, error="error.invalid")
        db.add(
            Activity(contact_id=contact.id, author_id=user.id, **note.model_dump())
        )
        db.commit()
        return RedirectResponse(f"/app/contacts/{contact_id}", status_code=303)

    @router.post("/contacts/{contact_id}/delete")
    def remove(
        contact_id: int,
        _: User = Depends(require_admin),
        __: FormData = Depends(checked_form),
        db: Session = Depends(get_db),
    ):
        contact = get_or_404(db, Contact, contact_id)
        # Erases everything about the person, for data-deletion requests.
        for model in (Activity, Deal, Task):
            db.execute(delete(model).where(model.contact_id == contact.id))
        db.delete(contact)
        db.commit()
        return RedirectResponse("/app/contacts", status_code=303)

    return router
