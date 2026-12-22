from __future__ import annotations

from collections import defaultdict

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload
from starlette.datastructures import FormData

from app.forms import CURRENCIES, STAGES, DealForm
from app.models import Contact, Deal, User
from app.services import (
    active_users,
    get_or_404,
    owner_choices,
    references_exist,
)
from app.web import checked_form, current_user, get_db, render, require_admin

BOARD_LIMIT = 500
CONTACT_CHOICES = 1000


def _choices(db: Session, current: Contact | None = None) -> dict[str, object]:
    contacts = list(
        db.execute(
            select(Contact.id, Contact.name)
            .order_by(Contact.created_at.desc(), Contact.id.desc())
            .limit(CONTACT_CHOICES)
        )
    )
    # Without its option, saving a deal would silently unlink an older contact.
    if current is not None and all(row.id != current.id for row in contacts):
        contacts.append(current)
    return {
        "contacts": contacts,
        "users": active_users(db),
        "stages": STAGES,
        "currencies": CURRENCIES,
    }


def _board(
    request: Request, db: Session, user: User, error: str | None = None
):
    deals = db.scalars(
        select(Deal)
        .options(selectinload(Deal.contact), selectinload(Deal.owner))
        .order_by(Deal.id.desc())
        .limit(BOARD_LIMIT)
    ).all()
    columns: dict[str, list[Deal]] = {stage: [] for stage in STAGES}
    for deal in deals:
        columns[deal.stage].append(deal)
    # Totals come from SQL, so they stay correct past the card limit.
    totals: dict[str, dict[str, int]] = defaultdict(dict)
    counts: dict[str, int] = defaultdict(int)
    for stage, currency, count, total in db.execute(
        select(
            Deal.stage, Deal.currency, func.count(), func.sum(Deal.amount_cents)
        ).group_by(Deal.stage, Deal.currency)
    ):
        totals[stage][currency] = int(total)
        counts[stage] += count
    context = {"columns": columns, "totals": totals, "counts": counts}
    context |= {"error": error, **_choices(db)}
    return render(
        request,
        "app/deals.html",
        context,
        user=user,
        status_code=400 if error else 200,
    )


def _save(db: Session, deal: Deal, form: FormData) -> bool:
    try:
        data = DealForm.model_validate(dict(form))
    except ValidationError:
        return False
    if not references_exist(db, [(Contact, data.contact_id), (User, data.owner_id)]):
        return False
    for field, value in data.model_dump(exclude={"amount"}).items():
        setattr(deal, field, value)
    deal.amount_cents = int(round(data.amount * 100))
    db.add(deal)
    db.commit()
    return True


def create_router() -> APIRouter:
    router = APIRouter(prefix="/app/deals")

    @router.get("")
    def board(
        request: Request,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ):
        return _board(request, db, user)

    @router.post("")
    def create(
        request: Request,
        user: User = Depends(current_user),
        form: FormData = Depends(checked_form),
        db: Session = Depends(get_db),
    ):
        deal = Deal()
        if not _save(db, deal, form):
            return _board(request, db, user, error="error.invalid")
        if deal.owner_id is None:
            deal.owner_id = user.id
            db.commit()
        return RedirectResponse(f"/app/deals/{deal.id}", status_code=303)

    @router.get("/{deal_id}")
    def detail(
        request: Request,
        deal_id: int,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ):
        deal = get_or_404(db, Deal, deal_id)
        context = {"deal": deal, **_choices(db, deal.contact)}
        context["users"] = owner_choices(db, deal.owner)
        return render(request, "app/deal.html", context, user=user)

    @router.post("/{deal_id}")
    def update(
        request: Request,
        deal_id: int,
        user: User = Depends(current_user),
        form: FormData = Depends(checked_form),
        db: Session = Depends(get_db),
    ):
        if not _save(db, get_or_404(db, Deal, deal_id), form):
            db.rollback()
            return _board(request, db, user, error="error.invalid")
        return RedirectResponse(f"/app/deals/{deal_id}", status_code=303)

    @router.post("/{deal_id}/stage")
    def move(
        request: Request,
        deal_id: int,
        user: User = Depends(current_user),
        form: FormData = Depends(checked_form),
        db: Session = Depends(get_db),
    ):
        deal = get_or_404(db, Deal, deal_id)
        stage = form.get("stage")
        if stage not in STAGES:
            return _board(request, db, user, error="error.invalid")
        deal.stage = stage
        db.commit()
        return RedirectResponse("/app/deals", status_code=303)

    @router.post("/{deal_id}/delete")
    def remove(
        deal_id: int,
        _: User = Depends(require_admin),
        __: FormData = Depends(checked_form),
        db: Session = Depends(get_db),
    ):
        db.delete(get_or_404(db, Deal, deal_id))
        db.commit()
        return RedirectResponse("/app/deals", status_code=303)

    return router
