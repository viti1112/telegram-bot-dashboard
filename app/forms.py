"""Validation of CRM form input and incoming leads."""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

EMAIL_PATTERN = r"^$|^[^@\s]+@[^@\s]+\.[^@\s]+$"
PHONE_PATTERN = r"^$|^\+?[0-9 ()-]{5,30}$"
TELEGRAM_PATTERN = r"^$|^[A-Za-z0-9_]{4,32}$"
STATUSES = ("lead", "client", "archived")
STAGES = ("new", "qualified", "proposal", "negotiation", "won", "lost")
OPEN_STAGES = STAGES[:4]
CURRENCIES = ("EUR", "USD", "RUB")
ACTIVITY_KINDS = ("note", "call", "message", "meeting")
ROLES = ("admin", "manager")
MAX_AMOUNT = Decimal(1000000000000)


def clean_text(value: str) -> str:
    """Drop NUL characters, which PostgreSQL cannot store in text."""
    return value.replace("\x00", "")


class Form(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    @model_validator(mode="before")
    @classmethod
    def strip_nul(cls, data: object) -> object:
        if not isinstance(data, dict):
            return data
        return {
            key: clean_text(value) if isinstance(value, str) else value
            for key, value in data.items()
        }


class ContactForm(Form):
    name: str = Field(min_length=1, max_length=120)
    company: str = Field(default="", max_length=120)
    email: str = Field(default="", max_length=200, pattern=EMAIL_PATTERN)
    phone: str = Field(default="", pattern=PHONE_PATTERN)
    telegram_username: str = Field(default="", pattern=TELEGRAM_PATTERN)
    tags: str = Field(default="", max_length=200)
    status: Literal["lead", "client", "archived"] = "lead"
    owner_id: int | None = None

    @field_validator("telegram_username", mode="before")
    @classmethod
    def strip_at(cls, value: object) -> object:
        return value.strip().removeprefix("@") if isinstance(value, str) else value

    @field_validator("email", "telegram_username")
    @classmethod
    def lowercase(cls, value: str) -> str:
        return value.lower()

    @field_validator("owner_id", mode="before")
    @classmethod
    def empty_is_none(cls, value: object) -> object:
        return None if value == "" else value


class ContactRequest(ContactForm):
    """A person asking to be contacted, through a bot or the website."""

    message: str = Field(default="", max_length=2000)

    @model_validator(mode="after")
    def needs_contact_method(self) -> ContactRequest:
        if not (self.email or self.phone or self.telegram_username):
            raise ValueError("A way to reply is required")
        return self


class ActivityForm(Form):
    kind: Literal["note", "call", "message", "meeting"] = "note"
    body: str = Field(min_length=1, max_length=4000)


class DealForm(Form):
    title: str = Field(min_length=1, max_length=160)
    contact_id: int | None = None
    owner_id: int | None = None
    amount: Decimal = Decimal(0)
    currency: Literal["EUR", "USD", "RUB"] = "EUR"
    stage: Literal[
        "new", "qualified", "proposal", "negotiation", "won", "lost"
    ] = "new"
    expected_close: date | None = None

    @field_validator("contact_id", "owner_id", "expected_close", mode="before")
    @classmethod
    def empty_is_none(cls, value: object) -> object:
        return None if value == "" else value

    @field_validator("amount", mode="before")
    @classmethod
    def parse_amount(cls, value: object) -> Decimal:
        text = str(value).replace(" ", "").replace(",", ".") or "0"
        try:
            amount = Decimal(text)
        except InvalidOperation as exc:
            raise ValueError("Invalid amount") from exc
        if not amount.is_finite() or not 0 <= amount <= MAX_AMOUNT:
            raise ValueError("Amount is out of range")
        return amount


class TaskForm(Form):
    title: str = Field(min_length=1, max_length=200)
    due_date: date | None = None
    assignee_id: int | None = None
    contact_id: int | None = None

    @field_validator("due_date", "assignee_id", "contact_id", mode="before")
    @classmethod
    def empty_is_none(cls, value: object) -> object:
        return None if value == "" else value


class UserForm(Form):
    username: str = Field(pattern=r"^[A-Za-z0-9_.@-]{3,64}$")
    name: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=12, max_length=200)
    role: Literal["admin", "manager"] = "manager"


class UserUpdateForm(Form):
    name: str = Field(min_length=1, max_length=120)
    role: Literal["admin", "manager"]
    password: str = Field(default="", max_length=200)
    is_active: bool = False

    @field_validator("password")
    @classmethod
    def blank_or_long(cls, value: str) -> str:
        if value and len(value) < 12:
            raise ValueError("Password is too short")
        return value
