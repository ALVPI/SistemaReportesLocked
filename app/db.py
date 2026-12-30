"""Motor y sesión asíncrona de base de datos, e inicialización del esquema."""
from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from pathlib import Path

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import settings
from app.models import Base

logger = logging.getLogger(__name__)

engine = create_async_engine(settings.database_url, echo=False, pool_pre_ping=True)

SessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)

if settings.database_url.startswith("sqlite"):

    @event.listens_for(engine.sync_engine, "connect")
    def _sqlite_pragmas(dbapi_connection, _connection_record) -> None:  # pragma: no cover
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA busy_timeout=5000")
        finally:
            cursor.close()


def _ensure_sqlite_directory() -> None:
    """Crea el directorio del fichero SQLite si no existe."""
    url = settings.database_url
    if not url.startswith("sqlite"):
        return
    if ":///" not in url:
        return
    path_part = url.split(":///", 1)[1].split("?", 1)[0]
    if not path_part or path_part == ":memory:":
        return
    parent = Path(path_part).parent
    if str(parent) not in ("", "."):
        parent.mkdir(parents=True, exist_ok=True)


async def init_db() -> None:
    """Crea las tablas y siembra los roles admin definidos en ADMIN_IDS."""
    _ensure_sqlite_directory()
    settings.upload_path.mkdir(parents=True, exist_ok=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    # Import local para evitar dependencia circular en tiempo de carga
    from app import services

    async with SessionLocal() as session:
        await services.seed_admin_roles(session)
        await services.bootstrap_panel_admin(session)
    logger.info("Base de datos inicializada: %s", settings.database_url)


async def get_session() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session:
        yield session
