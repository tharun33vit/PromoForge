"""Shared PostgreSQL 16 fixtures for Phase 4A integration tests."""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings


@pytest.fixture(scope="session")
def pg_engine() -> Engine:
    """Create a real PostgreSQL 16 engine matching migrated docker-compose DB."""
    engine = create_engine(
        settings.database_url,
        pool_size=20,
        max_overflow=20,
        pool_pre_ping=True,
    )
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
        ver = conn.scalar(text("SELECT version_num FROM alembic_version"))
        assert ver == "20261208_0001", f"Expected migration 20261208_0001, got {ver!r}"
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def pg_session_factory(pg_engine: Engine) -> sessionmaker[Session]:
    """Return sessionmaker bound to live PostgreSQL 16 engine."""
    return sessionmaker(
        autocommit=False, autoflush=False, expire_on_commit=False, bind=pg_engine
    )
