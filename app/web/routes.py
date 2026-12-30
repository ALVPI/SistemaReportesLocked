"""Rutas del panel web: login, tickets, usuarios y cambio de contraseña."""
from __future__ import annotations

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
    PANEL_ROLE_VALUES,
    PRIORITY_LABELS,
    PRIORITY_VALUES,
    ROLE_LABELS,
    STATUS_LABELS,
    STATUS_VALUES,
    Role,
    category_label,
    format_datetime,
    priority_label,
    role_label,
    status_label,
)

logger = logging.getLogger(__name__)

router = APIRouter()

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
templates.env.filters["status_label"] = status_label
templates.env.filters["priority_label"] = priority_label
templates.env.filters["category_label"] = category_label
templates.env.filters["role_label"] = role_label
templates.env.filters["fmt_dt"] = format_datetime

PER_PAGE = 20
UPLOAD_FILENAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,100}\.(?:jpg|jpeg|png|webp)$", re.IGNORECASE)


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------

def _current_user(request: Request) -> dict:
    return {
        "id": request.session.get("user_id"),
        "username": request.session.get("username") or "",
        "display_name": request.session.get("display_name") or request.session.get("username") or "",
        "role": request.session.get("role") or "",
    }


def _logged_user(request: Request) -> str | None:
    user = request.session.get("username")
    return user or None


def _is_admin(request: Request) -> bool:
    return request.session.get("role") == Role.ADMIN.value


def _set_flash(request: Request, level: str, message: str) -> None:
    request.session["flash"] = [level, message]


def _context(request: Request, **kwargs) -> dict:
    user = _current_user(request)
    return {
        "request": request,
        "logged_user": _logged_user(request),
        "current_user": user,
        "is_admin": user["role"] == Role.ADMIN.value,
        "can_manage": services.can_manage_role(user["role"]) if user["role"] else False,
        "flash": request.session.pop("flash", None),
        "statuses": STATUS_VALUES,
        "priorities": PRIORITY_VALUES,
        "categories": settings.category_list,
        "panel_roles": PANEL_ROLE_VALUES,
        "STATUS_LABELS": STATUS_LABELS,
        "PRIORITY_LABELS": PRIORITY_LABELS,
        "CATEGORY_LABELS": CATEGORY_LABELS,
        "ROLE_LABELS": ROLE_LABELS,
        **kwargs,
    }


def _require_admin(request: Request) -> RedirectResponse | None:
    if not _is_admin(request):
        _set_flash(request, "error", "Solo los administradores pueden gestionar usuarios.")
        return RedirectResponse(url="/", status_code=303)
    return None


def _redirect_detail(ticket_id: int) -> RedirectResponse:
    return RedirectResponse(url=f"/tickets/{ticket_id}", status_code=303)


def _actor_name(request: Request) -> str:
    user = _logged_user(request) or "admin"
    return f"Panel web ({user})"


def _actor_role(request: Request) -> str | None:
    return request.session.get("role")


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
    if request.session.get("user_id"):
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
    async with SessionLocal() as session:
        user = await services.authenticate_panel_user(session, username, password)
    if user is None:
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
    request.session["user_id"] = user.id
    request.session["username"] = user.username
    request.session["role"] = user.role
    request.session["display_name"] = user.display_name or user.username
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
                    actor_role=_actor_role(request),
                    enforce_permissions=True,
                )
            except services.TicketNotFoundError as exc:
                raise HTTPException(status_code=404, detail=str(exc))
            except (services.PermissionDeniedError, ValueError) as exc:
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
                    actor_role=_actor_role(request),
                    enforce_permissions=True,
                )
            except services.TicketNotFoundError as exc:
                raise HTTPException(status_code=404, detail=str(exc))
            except (services.PermissionDeniedError, ValueError) as exc:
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
                    actor_role=_actor_role(request),
                    enforce_permissions=True,
                )
            except services.TicketNotFoundError as exc:
                raise HTTPException(status_code=404, detail=str(exc))
            except (services.PermissionDeniedError, ValueError) as exc:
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
                    actor_role=_actor_role(request),
                    enforce_permissions=True,
                )
            except services.TicketNotFoundError as exc:
                raise HTTPException(status_code=404, detail=str(exc))
            except (services.PermissionDeniedError, ValueError) as exc:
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
# Gestión de usuarios (solo admin)
# ---------------------------------------------------------------------------

@router.get("/users", response_class=HTMLResponse, name="users_list")
async def users_list(request: Request):
    redirect = _require_admin(request)
    if redirect is not None:
        return redirect
    async with SessionLocal() as session:
        users = await services.list_panel_users(session)
    return templates.TemplateResponse(
        request=request,
        name="users.html",
        context=_context(request, users=users),
    )


@router.get("/users/new", response_class=HTMLResponse, name="user_new_page")
async def user_new_page(request: Request):
    redirect = _require_admin(request)
    if redirect is not None:
        return redirect
    return templates.TemplateResponse(
        request=request,
        name="user_form.html",
        context=_context(request, form={}, error=None),
    )


@router.post("/users/new", response_class=HTMLResponse, name="user_new_submit")
async def user_new_submit(
    request: Request,
    username: str = Form(""),
    display_name: str = Form(""),
    role: str = Form(""),
    password: str = Form(""),
):
    redirect = _require_admin(request)
    if redirect is not None:
        return redirect
    form = {
        "username": username,
        "display_name": display_name,
        "role": role,
    }
    try:
        async with SessionLocal() as session:
            user = await services.create_panel_user(
                session,
                username=username,
                display_name=display_name,
                role=role,
                password=password,
            )
    except ValueError as exc:
        return templates.TemplateResponse(
            request=request,
            name="user_form.html",
            context=_context(request, form=form, error=str(exc)),
            status_code=400,
        )
    _set_flash(request, "ok", f"Usuario «{user.username}» creado.")
    return RedirectResponse(url="/users", status_code=303)


@router.post("/users/{user_id}/toggle", name="user_toggle")
async def user_toggle(request: Request, user_id: int):
    redirect = _require_admin(request)
    if redirect is not None:
        return redirect
    async with SessionLocal() as session:
        target = await services.get_panel_user(session, user_id)
        if target is None:
            raise HTTPException(status_code=404, detail="Usuario no encontrado")
        if target.is_active and target.id == request.session.get("user_id"):
            _set_flash(request, "error", "No puedes desactivar tu propia cuenta.")
            return RedirectResponse(url="/users", status_code=303)
        try:
            updated = await services.set_panel_user_active(session, user_id, not target.is_active)
        except services.PanelUserNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
    state = "activado" if updated.is_active else "desactivado"
    _set_flash(request, "ok", f"Usuario «{updated.username}» {state}.")
    return RedirectResponse(url="/users", status_code=303)


@router.get("/users/{user_id}/password", response_class=HTMLResponse, name="user_password_page")
async def user_password_page(request: Request, user_id: int):
    redirect = _require_admin(request)
    if redirect is not None:
        return redirect
    async with SessionLocal() as session:
        target = await services.get_panel_user(session, user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")
    return templates.TemplateResponse(
        request=request,
        name="password_reset.html",
        context=_context(request, target=target, error=None),
    )


@router.post("/users/{user_id}/password", response_class=HTMLResponse, name="user_password_submit")
async def user_password_submit(
    request: Request,
    user_id: int,
    password: str = Form(""),
):
    redirect = _require_admin(request)
    if redirect is not None:
        return redirect
    try:
        async with SessionLocal() as session:
            target = await services.reset_panel_user_password(session, user_id, password)
    except services.PanelUserNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        async with SessionLocal() as session:
            target = await services.get_panel_user(session, user_id)
        if target is None:
            raise HTTPException(status_code=404, detail="Usuario no encontrado")
        return templates.TemplateResponse(
            request=request,
            name="password_reset.html",
            context=_context(request, target=target, error=str(exc)),
            status_code=400,
        )
    _set_flash(request, "ok", f"Contraseña de «{target.username}» actualizada.")
    return RedirectResponse(url="/users", status_code=303)


# ---------------------------------------------------------------------------
# Cambio de contraseña propia (cualquier usuario logueado)
# ---------------------------------------------------------------------------

@router.get("/mi-cuenta/password", response_class=HTMLResponse, name="password_change_page")
async def password_change_page(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="password_change.html",
        context=_context(request, error=None),
    )


@router.post("/mi-cuenta/password", response_class=HTMLResponse, name="password_change_submit")
async def password_change_submit(
    request: Request,
    current_password: str = Form(""),
    new_password: str = Form(""),
    confirm_password: str = Form(""),
):
    if new_password != confirm_password:
        return templates.TemplateResponse(
            request=request,
            name="password_change.html",
            context=_context(request, error="Las contraseñas nuevas no coinciden."),
            status_code=400,
        )
    user_id = request.session.get("user_id")
    try:
        async with SessionLocal() as session:
            await services.change_panel_user_password(
                session,
                int(user_id),
                current_password,
                new_password,
            )
    except (services.PanelUserNotFoundError, services.PermissionDeniedError, ValueError, TypeError) as exc:
        return templates.TemplateResponse(
            request=request,
            name="password_change.html",
            context=_context(request, error=str(exc)),
            status_code=400,
        )
    _set_flash(request, "ok", "Contraseña actualizada correctamente.")
    return RedirectResponse(url="/mi-cuenta/password", status_code=303)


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
