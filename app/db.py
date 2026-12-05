from __future__ import annotations

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from sqlalchemy.pool import StaticPool


class Base(DeclarativeBase):
    pass


def create_database(database_url: str) -> tuple[Engine, sessionmaker]:
    options: dict[str, object] = {"pool_pre_ping": True}
    if database_url.startswith("sqlite"):
        options["connect_args"] = {"check_same_thread": False}
        if database_url in {"sqlite://", "sqlite:///:memory:"}:
            options["poolclass"] = StaticPool

    engine = create_engine(database_url, **options)
    return engine, sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def ensure_schema(engine: Engine) -> None:
    Base.metadata.create_all(engine)

    from app.models import Event

    columns = {column["name"] for column in inspect(engine).get_columns("events")}
    with engine.begin() as connection:
        if "user_key" not in columns:
            connection.execute(
                text("ALTER TABLE events ADD COLUMN user_key VARCHAR(64)")
            )
        if "occurred_at_provided" not in columns:
            connection.execute(
                text("ALTER TABLE events ADD COLUMN occurred_at_provided BOOLEAN")
            )

    for index in Event.__table__.indexes:
        index.create(bind=engine, checkfirst=True)
