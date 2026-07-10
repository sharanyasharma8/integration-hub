"""
Database engine, session management, and the declarative base.

This module owns three distinct lifetimes, and keeps them explicitly
separate:

1. `engine`      — one per process. Holds the connection pool.
2. `SessionLocal`— a factory that produces a new Session per request.
3. `get_db()`    — a FastAPI dependency that yields a Session and
                    guarantees it is closed after the request,
                    regardless of success or failure.

`Base` is exported from here specifically so that every model in
`app/models/` and Alembic's `env.py` import the *same* declarative
base. Two different Base instances would cause Alembic's autogenerate
to silently miss your models — a common, hard-to-diagnose mistake.
"""

from collections.abc import Generator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import settings

engine = create_engine(
    settings.DATABASE_URL,
    pool_size=settings.DATABASE_POOL_SIZE,
    max_overflow=settings.DATABASE_MAX_OVERFLOW,
    pool_pre_ping=True,  # Detects and discards stale/dead connections before use.
    future=True,
)

SessionLocal = sessionmaker(
    bind=engine,
    autocommit=False,
    autoflush=False,
    expire_on_commit=False,
)


class Base(DeclarativeBase):
    """
    Shared declarative base for all ORM models.

    Every model in app/models/ must inherit from this class so that
    Alembic (see alembic/env.py) can discover the full schema via
    `Base.metadata` for autogenerate.
    """

    pass


def get_db() -> Generator[Session, None, None]:
    """
    FastAPI dependency that yields a database session scoped to a
    single request.

    Usage:
        def my_route(db: Session = Depends(get_db)):
            ...

    The try/finally guarantees the session is closed even if the
    route raises an exception — connections must never leak back to
    the pool in a half-used state.
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
