# @trace scaffold
from collections.abc import Iterator

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool


class Base(DeclarativeBase):
    """Every ORM table of every bounded context derives from this base."""


def make_engine(url: str) -> Engine:
    if url.startswith("sqlite") and ":memory:" in url:
        # Unit tests: one shared in-memory database for every session.
        return create_engine(url, poolclass=StaticPool, connect_args={"check_same_thread": False})
    return create_engine(url, pool_pre_ping=True)


def make_sessions(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False)


def session_scope(sessions: sessionmaker[Session]) -> Iterator[Session]:
    """One session per request: commit on success, roll back on error."""
    session = sessions()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
