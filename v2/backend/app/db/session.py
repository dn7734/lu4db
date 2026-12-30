"""SQLAlchemy 2.0 dual-engine session factory (PostgreSQL 17 & local SQLite WAL)."""

import os
from typing import Any, Generator

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import settings


class Base(DeclarativeBase):
    pass


def _make_engine(db_url: str) -> Engine:
    is_sqlite = db_url.startswith("sqlite")
    if is_sqlite:
        db_file = db_url.replace("sqlite:///", "", 1)
        if db_file and db_file != ":memory:":
            parent = os.path.dirname(os.path.abspath(db_file))
            if parent:
                os.makedirs(parent, exist_ok=True)
        eng = create_engine(
            db_url,
            connect_args={"check_same_thread": False, "timeout": 30.0},
            future=True,
        )

        @event.listens_for(eng, "connect")
        def _set_sqlite_pragmas(dbapi_conn: Any, _conn_record: Any) -> None:
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL;")
            cur.execute("PRAGMA foreign_keys=ON;")
            cur.execute("PRAGMA synchronous=NORMAL;")
            cur.execute("PRAGMA busy_timeout=15000;")
            cur.close()

        return eng

    return create_engine(
        db_url,
        pool_pre_ping=True,
        pool_size=10,
        max_overflow=20,
        future=True,
    )


engine: Engine = _make_engine(settings.database_url)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def configure_database(db_url: str) -> Engine:
    """Rebind global engine/sessionmaker (used by tests & migration CLI)."""
    global engine, SessionLocal
    engine = _make_engine(db_url)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    return engine


def ensure_v2_schema_upgrades(target_engine: Any = None) -> None:
    """Idempotent additive column migrations for existing PostgreSQL/SQLite v2 databases."""
    eng = target_engine or engine
    try:
        insp = inspect(eng)
        tables = set(insp.get_table_names())
        is_sqlite = eng.dialect.name == "sqlite"
        if "tavern_lots" in tables:
            cols = {c.get("name") for c in insp.get_columns("tavern_lots")}
            upgrades = [
                ("skills", "TEXT NOT NULL DEFAULT '[]'" if is_sqlite else "JSONB NOT NULL DEFAULT '[]'::jsonb"),
                ("gender", "VARCHAR(16) NOT NULL DEFAULT ''"),
                ("chibi", "VARCHAR(64) NOT NULL DEFAULT ''"),
            ]
            for col_name, col_type in upgrades:
                if col_name not in cols:
                    with eng.begin() as conn:
                        conn.execute(text(f"ALTER TABLE tavern_lots ADD COLUMN {col_name} {col_type}"))
        if "catalog_items" in tables:
            cat_cols = {c.get("name") for c in insp.get_columns("catalog_items")}
            cat_upgrades = [
                ("giran_info_price", "BIGINT NOT NULL DEFAULT 0"),
                ("giran_info_meta", "TEXT" if is_sqlite else "JSONB"),
            ]
            for col_name, col_type in cat_upgrades:
                if col_name not in cat_cols:
                    with eng.begin() as conn:
                        conn.execute(text(f"ALTER TABLE catalog_items ADD COLUMN {col_name} {col_type}"))
    except Exception:
        pass


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
