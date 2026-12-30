"""Rutas del panel web: login, listado de tickets, detalle y acciones."""
from __future__ import annotations

import hmac
import logging
import math
import re
from pathlib import Path

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from app import notify, services
from app.config import settings
from app.db import SessionLocal
from app.models import (
    CATEGORY_LABELS,
    PRIORITY_LABELS,
    PRIORITY_VALUES,
    STATUS_LABELS,
    STATUS_VALUES,
    category_label,
    format_datetime,
    priority_label,
    status_label,
)

logger = logging.getLogger(__name__)

router = APIRouter()

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
templates.env.filters["status_label"] = status_label
templates.env.filters["priority_label"] = priority_label
templates.env.filters["category_label"] = category_label
templates.env.filters["fmt_dt"] = format_datetime

PER_PAGE = 20
UPLOAD_FILENAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,100}\.(?:jpg|jpeg|png|webp)$", re.IGNORECASE)


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------

def _logged_user(request: Request) -> str | None:
    return request.session.get("user")


def _set_flash(request: Request, level: str, message: str) -> None:
    request.session["flash"] = [level, message]


def _context(request: Request, **kwargs) -> dict:
    return {
        "request": request,
        "logged_user": _logged_user(request),
        "flash": request.session.pop("flash", None),
        "statuses": STATUS_VALUES,
        "priorities": PRIORITY_VALUES,
        "categories": settings.category_list,
        "STATUS_LABELS": STATUS_LABELS,
        "PRIORITY_LABELS": PRIORITY_LABELS,
        "CATEGORY_LABELS": CATEGORY_LABELS,
        **kwargs,
    }


def _redirect_detail(ticket_id: int) -> RedirectResponse:
    return RedirectResponse(url=f"/tickets/{ticket_id}", status_code=303)


def _actor_name(request: Request) -> str:
    user = _logged_user(request) or "admin"
    return f"Panel web ({user})"


async def _sync_channel(ticket) -> None:
    try:
        await notify.update_channel_message(None, ticket)
    except Exception:  # pragma: no cover - notify ya captura errores
        logger.exception("Error sincronizando el canal para el ticket #%s", ticket.id)


# ---------------------------------------------------------------------------
# Salud (público)
# ---------------------------------------------------------------------------

@router.get("/health", name="health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


# ---------------------------------------------------------------------------
# Autenticación
# ---------------------------------------------------------------------------

@router.get("/login", response_class=HTMLResponse, name="login_page")
async def login_page(request: Request):
    if _logged_user(request):
        return RedirectResponse(url="/", status_code=303)
    return templates.TemplateResponse(
        request=request,
        name="login.html",
        context={"request": request, "logged_user": None, "error": None},
    )


@router.post("/login", response_class=HTMLResponse, name="login_submit")
async def login_submit(
    request: Request,
    username: str = Form(""),
    password: str = Form(""),
):
    user_ok = hmac.compare_digest(username.strip().encode("utf-8"), settings.web_admin_user.encode("utf-8"))
    pass_ok = hmac.compare_digest(password.encode("utf-8"), settings.web_admin_password.encode("utf-8"))
    if not (user_ok and pass_ok):
        logger.warning("Intento de login fallido para usuario %r", username.strip()[:64])
        return templates.TemplateResponse(
            request=request,
            name="login.html",
            context={
                "request": request,
                "logged_user": None,
                "error": "Usuario o contraseña incorrectos.",
            },
            status_code=401,
        )
    request.session.clear()
    request.session["user"] = username.strip()
    return RedirectResponse(url="/", status_code=303)


@router.post("/logout", name="logout")
async def logout(request: Request):
    request.session.clear()
    return RedirectResponse(url="/login", status_code=303)


# ---------------------------------------------------------------------------
# Listado de tickets
# ---------------------------------------------------------------------------

@router.get("/", response_class=HTMLResponse, name="dashboard")
async def dashboard(
    request: Request,
    estado: str = "",
    prioridad: str = "",
    categoria: str = "",
    page: int = 1,
):
    status = estado if estado in STATUS_VALUES else None
    priority = prioridad if prioridad in PRIORITY_VALUES else None
    category = categoria if categoria in settings.category_list else None

    page = max(1, page)
    async with SessionLocal() as session:
        tickets = await services.list_tickets(
            session,
            status=status,
            priority=priority,
            category=category,
            limit=PER_PAGE,
            offset=(page - 1) * PER_PAGE,
        )
        total = await services.count_tickets(
            session,
            status=status,
            priority=priority,
            category=category,
        )
        stats = await services.count_by_status(session)

    total_pages = max(1, math.ceil(total / PER_PAGE))
    if page > total_pages:
        page = total_pages

    return templates.TemplateResponse(
        request=request,
        name="tickets.html",
        context=_context(
            request,
            tickets=tickets,
            total=total,
            stats=stats,
            page=page,
            total_pages=total_pages,
            per_page=PER_PAGE,
            filters={"estado": status or "", "prioridad": priority or "", "categoria": category or ""},
        ),
    )


# ---------------------------------------------------------------------------
# Detalle de ticket
# ---------------------------------------------------------------------------

@router.get("/tickets/{ticket_id}", response_class=HTMLResponse, name="ticket_detail")
async def ticket_detail(request: Request, ticket_id: int):
    async with SessionLocal() as session:
        ticket = await services.get_ticket(session, ticket_id)
    if ticket is None:
        raise HTTPException(status_code=404, detail="Ticket no encontrado")
    return templates.TemplateResponse(
        request=request,
        name="ticket_detail.html",
        context=_context(request, ticket=ticket),
    )


# ---------------------------------------------------------------------------
# Acciones sobre tickets (POST)
# ---------------------------------------------------------------------------

@router.post("/tickets/{ticket_id}/status", name="action_status")
async def action_status(request: Request, ticket_id: int, status: str = Form("")):
    try:
        async with SessionLocal() as session:
            try:
                ticket = await services.update_status(
                    session,
                    ticket_id,
                    status,
                    actor_id=None,
                    actor_name=_actor_name(request),
                    enforce_permissions=False,
                )
            except services.TicketNotFoundError as exc:
                raise HTTPException(status_code=404, detail=str(exc))
            except ValueError as exc:
                _set_flash(request, "error", str(exc))
                return _redirect_detail(ticket_id)
        await _sync_channel(ticket)
    except HTTPException:
        raise
    except Exception:
        logger.exception("Error cambiando estado del ticket #%s", ticket_id)
        _set_flash(request, "error", "No se pudo cambiar el estado del ticket.")
        return _redirect_detail(ticket_id)
    _set_flash(request, "ok", f"Estado actualizado a «{status_label(ticket.status)}».")
    return _redirect_detail(ticket_id)


@router.post("/tickets/{ticket_id}/priority", name="action_priority")
async def action_priority(request: Request, ticket_id: int, priority: str = Form("")):
    try:
        async with SessionLocal() as session:
            try:
                ticket = await services.update_priority(
                    session,
                    ticket_id,
                    priority,
                    actor_id=None,
                    actor_name=_actor_name(request),
                    enforce_permissions=False,
                )
            except services.TicketNotFoundError as exc:
                raise HTTPException(status_code=404, detail=str(exc))
            except ValueError as exc:
                _set_flash(request, "error", str(exc))
                return _redirect_detail(ticket_id)
        await _sync_channel(ticket)
    except HTTPException:
        raise
    except Exception:
        logger.exception("Error cambiando prioridad del ticket #%s", ticket_id)
        _set_flash(request, "error", "No se pudo cambiar la prioridad del ticket.")
        return _redirect_detail(ticket_id)
    _set_flash(request, "ok", f"Prioridad actualizada a «{priority_label(ticket.priority)}».")
    return _redirect_detail(ticket_id)


@router.post("/tickets/{ticket_id}/assign", name="action_assign")
async def action_assign(
    request: Request,
    ticket_id: int,
    assignee_id: str = Form(""),
    assignee_name: str = Form(""),
):
    raw_id = assignee_id.strip()
    if raw_id == "":
        new_id: int | None = None
        new_name: str | None = None
    else:
        try:
            new_id = int(raw_id)
        except ValueError:
            _set_flash(request, "error", "El ID del responsable debe ser un número.")
            return _redirect_detail(ticket_id)
        if new_id <= 0:
            _set_flash(request, "error", "El ID del responsable debe ser un número positivo.")
            return _redirect_detail(ticket_id)
        new_name = assignee_name.strip() or None

    try:
        async with SessionLocal() as session:
            try:
                ticket = await services.assign_ticket(
                    session,
                    ticket_id,
                    assignee_id=new_id,
                    assignee_name=new_name,
                    actor_id=None,
                    actor_name=_actor_name(request),
                    enforce_permissions=False,
                )
            except services.TicketNotFoundError as exc:
                raise HTTPException(status_code=404, detail=str(exc))
            except ValueError as exc:
                _set_flash(request, "error", str(exc))
                return _redirect_detail(ticket_id)
        await _sync_channel(ticket)
    except HTTPException:
        raise
    except Exception:
        logger.exception("Error asignando el ticket #%s", ticket_id)
        _set_flash(request, "error", "No se pudo actualizar el responsable.")
        return _redirect_detail(ticket_id)

    if ticket.assignee_id is None:
        _set_flash(request, "ok", "Responsable eliminado.")
    else:
        _set_flash(request, "ok", f"Ticket asignado a {ticket.assignee_name or ticket.assignee_id}.")
    return _redirect_detail(ticket_id)


@router.post("/tickets/{ticket_id}/notes", name="action_note")
async def action_note(request: Request, ticket_id: int, text: str = Form("")):
    note_text = text.strip()
    if not note_text:
        _set_flash(request, "error", "La nota no puede estar vacía.")
        return _redirect_detail(ticket_id)
    try:
        async with SessionLocal() as session:
            try:
                await services.add_note(
                    session,
                    ticket_id,
                    note_text,
                    actor_id=None,
                    actor_name=_actor_name(request),
                    enforce_permissions=False,
                )
            except services.TicketNotFoundError as exc:
                raise HTTPException(status_code=404, detail=str(exc))
            except ValueError as exc:
                _set_flash(request, "error", str(exc))
                return _redirect_detail(ticket_id)
    except HTTPException:
        raise
    except Exception:
        logger.exception("Error añadiendo nota al ticket #%s", ticket_id)
        _set_flash(request, "error", "No se pudo añadir la nota.")
        return _redirect_detail(ticket_id)
    _set_flash(request, "ok", "Nota añadida.")
    return _redirect_detail(ticket_id)


# ---------------------------------------------------------------------------
# Adjuntos (solo usuarios autenticados; el middleware protege la ruta)
# ---------------------------------------------------------------------------

@router.get("/uploads/{filename}", name="uploaded_file")
async def uploaded_file(filename: str):
    if not UPLOAD_FILENAME_RE.fullmatch(filename):
        raise HTTPException(status_code=404, detail="Fichero no encontrado")
    uploads_dir = settings.upload_path.resolve()
    file_path = (uploads_dir / filename).resolve()
    if file_path.parent != uploads_dir or not file_path.is_file():
        raise HTTPException(status_code=404, detail="Fichero no encontrado")
    return FileResponse(path=str(file_path))
