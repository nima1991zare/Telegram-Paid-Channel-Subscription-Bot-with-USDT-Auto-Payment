"""Async database engine / session factory.

SQLite by default; Postgres is a drop-in swap — just change DB_URL to e.g.
    postgresql+asyncpg://user:pass@host/dbname
and add `asyncpg` to requirements.
"""

from __future__ import annotations

from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from bot.config import settings
from bot.models import Base

engine = create_async_engine(settings.db_url, echo=False, pool_pre_ping=True)

SessionMaker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


def _ensure_sqlite_dir() -> None:
    url = settings.db_url
    if url.startswith("sqlite"):
        # sqlite+aiosqlite:///./data/bot.db -> ./data/bot.db
        path = url.split("///", 1)[-1]
        parent = Path(path).parent
        parent.mkdir(parents=True, exist_ok=True)


async def init_db() -> None:
    _ensure_sqlite_dir()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
