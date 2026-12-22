from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.forms import OPEN_STAGES
from app.models import Contact, Deal, Task, User
from app.services import today
from app.web import current_user, get_db, render


def create_router() -> APIRouter:
    router = APIRouter()

    @router.get("/app")
    def overview(
        request: Request,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ):
        week_ago = datetime.now(UTC) - timedelta(days=7)
        open_value = db.execute(
            select(Deal.currency, func.sum(Deal.amount_cents))
            .where(Deal.stage.in_(OPEN_STAGES))
            .group_by(Deal.currency)
        ).all()
        my_tasks = db.scalars(
            select(Task)
            .options(selectinload(Task.contact))
            .where(Task.done_at.is_(None), Task.assignee_id == user.id)
            .order_by(Task.due_date.is_(None), Task.due_date)
            .limit(8)
        ).all()
        context = {
            "contact_count": db.scalar(select(func.count(Contact.id))),
            "new_count": db.scalar(
                select(func.count(Contact.id)).where(Contact.created_at >= week_ago)
            ),
            "overdue_count": db.scalar(
                select(func.count(Task.id)).where(
                    Task.done_at.is_(None), Task.due_date < today(request)
                )
            ),
            "open_value": [(currency, int(total)) for currency, total in open_value],
            "latest": db.scalars(
                select(Contact).order_by(Contact.created_at.desc()).limit(8)
            ).all(),
            "my_tasks": my_tasks,
            "today": today(request),
        }
        return render(request, "app/overview.html", context, user=user)

    return router
