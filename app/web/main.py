"""Aplicación FastAPI del panel web."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from app.config import (
    DEFAULT_WEB_PASSWORD,
    DEFAULT_WEB_SECRET,
    settings,
)
from app.db import SessionLocal, init_db
from app.models import PanelUser
from app.web.routes import router

logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent / "static"

PUBLIC_PATHS = {"/login", "/health"}


@asynccontextmanager
async def lifespan(_app: FastAPI):
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    if settings.web_admin_password == DEFAULT_WEB_PASSWORD:
        logger.warning(
            "WEB_ADMIN_PASSWORD (bootstrap inicial) tiene el valor por defecto; "
            "cámbiala en .env y/o cambia la contraseña del admin desde el panel."
        )
    if settings.web_secret_key == DEFAULT_WEB_SECRET:
        logger.warning("WEB_SECRET_KEY tiene el valor por defecto; define una clave larga y aleatoria en .env.")
    await init_db()
    logger.info("Panel web iniciado")
    yield


app = FastAPI(
    title="Panel de incidencias",
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)


# NOTA: este middleware se registra ANTES que SessionMiddleware para que
# SessionMiddleware sea el más externo y `request.session` esté disponible aquí.
@app.middleware("http")
async def require_login(request: Request, call_next):
    path = request.url.path
    is_public = path in PUBLIC_PATHS or path.startswith("/static/")
    if is_public:
        return await call_next(request)

    user_id = request.session.get("user_id")
    if not user_id:
        return RedirectResponse(url="/login", status_code=303)

    # Verifica que la cuenta siga existiendo y activa, y refresca sus datos de sesión.
    async with SessionLocal() as session:
        user = await session.get(PanelUser, user_id)
    if user is None or not user.is_active:
        request.session.clear()
        return RedirectResponse(url="/login", status_code=303)

    request.session["username"] = user.username
    request.session["role"] = user.role
    request.session["display_name"] = user.display_name or user.username
    return await call_next(request)


app.add_middleware(
    SessionMiddleware,
    secret_key=settings.web_secret_key,
    session_cookie="incidencias_session",
    max_age=60 * 60 * 12,
    same_site="lax",
    https_only=False,
)

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
app.include_router(router)
