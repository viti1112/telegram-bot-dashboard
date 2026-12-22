from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.datastructures import FormData

from app.forms import ROLES, UserForm, UserUpdateForm
from app.models import User
from app.security import hash_password
from app.services import get_or_404
from app.web import checked_form, get_db, render, require_admin


def _page(request: Request, db: Session, user: User, error: str | None = None):
    context = {
        "members": db.scalars(select(User).order_by(User.id)).all(),
        "roles": ROLES,
        "error": error,
    }
    return render(
        request,
        "app/team.html",
        context,
        user=user,
        status_code=400 if error else 200,
    )


def _removes_last_admin(db: Session, member: User, data: UserUpdateForm) -> bool:
    if not (member.is_admin and member.is_active):
        return False
    if data.role == "admin" and data.is_active:
        return False
    admins = db.scalar(
        select(func.count(User.id)).where(User.role == "admin", User.is_active)
    )
    return admins <= 1


def create_router() -> APIRouter:
    router = APIRouter(prefix="/app/team")

    @router.get("")
    def members(
        request: Request,
        user: User = Depends(require_admin),
        db: Session = Depends(get_db),
    ):
        return _page(request, db, user)

    @router.post("")
    def create(
        request: Request,
        user: User = Depends(require_admin),
        form: FormData = Depends(checked_form),
        db: Session = Depends(get_db),
    ):
        try:
            data = UserForm.model_validate(dict(form))
        except ValidationError:
            return _page(request, db, user, "error.invalid")
        if db.scalar(select(User.id).where(User.username == data.username)):
            return _page(request, db, user, "error.duplicate")
        db.add(
            User(
                username=data.username,
                name=data.name,
                role=data.role,
                password_hash=hash_password(data.password),
            )
        )
        db.commit()
        return RedirectResponse("/app/team", status_code=303)

    @router.post("/{member_id}")
    def update(
        request: Request,
        member_id: int,
        user: User = Depends(require_admin),
        form: FormData = Depends(checked_form),
        db: Session = Depends(get_db),
    ):
        member = get_or_404(db, User, member_id)
        try:
            data = UserUpdateForm.model_validate(dict(form))
        except ValidationError:
            return _page(request, db, user, "error.invalid")
        if _removes_last_admin(db, member, data):
            return _page(request, db, user, "error.last_admin")
        # Any change of access signs the member out everywhere.
        changed = (member.role, member.is_active) != (data.role, data.is_active)
        if data.password:
            member.password_hash = hash_password(data.password)
            changed = True
        member.name, member.role = data.name, data.role
        member.is_active = data.is_active
        if changed:
            member.session_version += 1
        db.commit()
        return RedirectResponse("/app/team", status_code=303)

    return router
