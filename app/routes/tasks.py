from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload
from starlette.datastructures import FormData

from app.forms import TaskForm
from app.models import Contact, Task, User
from app.services import active_users, get_or_404, references_exist, today
from app.web import checked_form, current_user, get_db, render

LIST_LIMIT = 300


def _page(
    request: Request,
    db: Session,
    user: User,
    show: str = "open",
    error: str | None = None,
):
    query = select(Task).options(
        selectinload(Task.assignee), selectinload(Task.contact)
    )
    if show == "done":
        query = query.where(Task.done_at.is_not(None)).order_by(Task.done_at.desc())
    else:
        query = query.where(Task.done_at.is_(None)).order_by(
            Task.due_date.is_(None), Task.due_date, Task.id
        )
        if show == "mine":
            query = query.where(Task.assignee_id == user.id)
    context = {
        "tasks": db.scalars(query.limit(LIST_LIMIT)).all(),
        "show": show,
        "users": active_users(db),
        "contacts": db.execute(
            select(Contact.id, Contact.name)
            .order_by(Contact.created_at.desc())
            .limit(1000)
        ).all(),
        "today": today(request),
        "error": error,
    }
    return render(
        request,
        "app/tasks.html",
        context,
        user=user,
        status_code=400 if error else 200,
    )


def create_router() -> APIRouter:
    router = APIRouter(prefix="/app/tasks")

    @router.get("")
    def task_list(
        request: Request,
        show: str = "open",
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ):
        show = show if show in {"open", "mine", "done"} else "open"
        return _page(request, db, user, show)

    @router.post("")
    def create(
        request: Request,
        user: User = Depends(current_user),
        form: FormData = Depends(checked_form),
        db: Session = Depends(get_db),
    ):
        try:
            data = TaskForm.model_validate(dict(form))
        except ValidationError:
            return _page(request, db, user, error="error.invalid")
        refs = [(Contact, data.contact_id), (User, data.assignee_id)]
        if not references_exist(db, refs):
            return _page(request, db, user, error="error.invalid")
        task = Task(**data.model_dump())
        task.assignee_id = task.assignee_id or user.id
        db.add(task)
        db.commit()
        return RedirectResponse("/app/tasks", status_code=303)

    @router.post("/{task_id}/toggle")
    def toggle(
        task_id: int,
        _: FormData = Depends(checked_form),
        db: Session = Depends(get_db),
    ):
        task = get_or_404(db, Task, task_id)
        task.done_at = None if task.done_at else datetime.now(UTC)
        db.commit()
        return RedirectResponse("/app/tasks", status_code=303)

    @router.post("/{task_id}/delete")
    def remove(
        task_id: int,
        _: FormData = Depends(checked_form),
        db: Session = Depends(get_db),
    ):
        db.delete(get_or_404(db, Task, task_id))
        db.commit()
        return RedirectResponse("/app/tasks", status_code=303)

    return router
