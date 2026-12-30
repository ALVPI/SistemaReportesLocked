"""Lógica de negocio compartida entre el bot y el panel web."""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import settings
from app.models import (
    MANAGER_ROLE_VALUES,
    PANEL_ROLE_VALUES,
    PRIORITY_VALUES,
    ROLE_VALUES,
    STATUS_VALUES,
    Attachment,
    PanelUser,
    Role,
    Ticket,
    TicketNote,
    TicketPriority,
    TicketStatus,
    UserRole,
    priority_label,
    status_label,
)
from app.security import hash_password, validate_password, verify_password

logger = logging.getLogger(__name__)


class ServiceError(Exception):
    """Error base de la capa de servicios."""


class TicketNotFoundError(ServiceError):
    """El ticket solicitado no existe."""


class PermissionDeniedError(ServiceError):
    """El usuario no tiene permisos para la acción solicitada."""


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Roles y permisos
# ---------------------------------------------------------------------------

async def seed_admin_roles(session: AsyncSession) -> None:
    """Asegura que los IDs de ADMIN_IDS tengan rol admin en la tabla roles."""
    ids = settings.admin_id_list
    if not ids:
        return
    changed = False
    for uid in ids:
        ur = await session.get(UserRole, uid)
        if ur is None:
            session.add(UserRole(user_id=uid, role=Role.ADMIN.value))
            changed = True
        elif ur.role != Role.ADMIN.value:
            ur.role = Role.ADMIN.value
            ur.updated_at = utcnow()
            changed = True
    if changed:
        await session.commit()


async def get_user_role(session: AsyncSession, user_id: int) -> str | None:
    ur = await session.get(UserRole, user_id)
    return ur.role if ur is not None else None


async def is_admin(session: AsyncSession, user_id: int | None) -> bool:
    if user_id is None:
        return False
    if user_id in settings.admin_id_set:
        return True
    return await get_user_role(session, user_id) == Role.ADMIN.value


async def can_manage(session: AsyncSession, user_id: int | None) -> bool:
    """admin, team_leader o zone_leader (o presente en ADMIN_IDS)."""
    if user_id is None:
        return False
    if user_id in settings.admin_id_set:
        return True
    return await get_user_role(session, user_id) in MANAGER_ROLE_VALUES


async def can_resolve(session: AsyncSession, user_id: int | None) -> bool:
    """Solo admin, team_leader o zone_leader pueden resolver/cerrar."""
    return await can_manage(session, user_id)


def can_manage_role(role: str | None) -> bool:
    """Comprueba permisos de gestión a partir de un rol (p. ej. usuario del panel)."""
    return (role or "").strip().lower() in MANAGER_ROLE_VALUES


def can_resolve_role(role: str | None) -> bool:
    return can_manage_role(role)


async def _actor_can_manage(session: AsyncSession, actor_id: int | None, actor_role: str | None) -> bool:
    if actor_role is not None:
        return can_manage_role(actor_role)
    return await can_manage(session, actor_id)


async def _actor_can_resolve(session: AsyncSession, actor_id: int | None, actor_role: str | None) -> bool:
    if actor_role is not None:
        return can_resolve_role(actor_role)
    return await can_resolve(session, actor_id)


async def set_user_role(
    session: AsyncSession,
    user_id: int,
    role: str,
    username: str | None = None,
) -> UserRole:
    role = (role or "").strip().lower()
    if role not in ROLE_VALUES:
        raise ValueError(
            f"Rol no válido: {role!r}. Valores permitidos: {', '.join(ROLE_VALUES)}."
        )
    if user_id <= 0:
        raise ValueError("ID de usuario inválido.")
    ur = await session.get(UserRole, user_id)
    if ur is None:
        ur = UserRole(user_id=user_id, role=role, username=username, created_at=utcnow(), updated_at=utcnow())
        session.add(ur)
    else:
        ur.role = role
        if username:
            ur.username = username
        ur.updated_at = utcnow()
    await session.commit()
    return ur


# ---------------------------------------------------------------------------
# Usuarios del panel web
# ---------------------------------------------------------------------------

class PanelUserNotFoundError(ServiceError):
    """El usuario del panel solicitado no existe."""


def normalize_username(username: str | None) -> str:
    return (username or "").strip().lower()


async def get_panel_user(session: AsyncSession, user_id: int) -> PanelUser | None:
    return await session.get(PanelUser, user_id)


async def get_panel_user_by_username(session: AsyncSession, username: str | None) -> PanelUser | None:
    normalized = normalize_username(username)
    if not normalized:
        return None
    result = await session.execute(select(PanelUser).where(PanelUser.username == normalized))
    return result.scalar_one_or_none()


async def list_panel_users(session: AsyncSession) -> list[PanelUser]:
    result = await session.execute(select(PanelUser).order_by(PanelUser.username))
    return list(result.scalars().all())


async def bootstrap_panel_admin(session: AsyncSession) -> PanelUser:
    """Crea el admin inicial desde entorno si no existe; nunca sobreescribe su contraseña."""
    username = normalize_username(settings.web_admin_user) or "admin"
    existing = await get_panel_user_by_username(session, username)
    if existing is not None:
        return existing
    now = utcnow()
    user = PanelUser(
        username=username,
        display_name="Administrador" if username == "admin" else username,
        password_hash=hash_password(settings.web_admin_password or ""),
        role=Role.ADMIN.value,
        is_active=True,
        created_at=now,
        updated_at=now,
    )
    session.add(user)
    await session.commit()
    await session.refresh(user)
    logger.info("Usuario admin del panel creado desde el entorno: %s", username)
    return user


async def authenticate_panel_user(
    session: AsyncSession,
    username: str,
    password: str,
) -> PanelUser | None:
    user = await get_panel_user_by_username(session, username)
    if user is None or not user.is_active:
        return None
    if not verify_password(password or "", user.password_hash):
        return None
    return user


async def create_panel_user(
    session: AsyncSession,
    *,
    username: str,
    display_name: str,
    role: str,
    password: str,
) -> PanelUser:
    username = normalize_username(username)
    if not username:
        raise ValueError("El nombre de usuario no puede estar vacío.")
    if len(username) > 64:
        raise ValueError("El nombre de usuario no puede superar 64 caracteres.")
    if any(ch.isspace() for ch in username):
        raise ValueError("El nombre de usuario no puede contener espacios.")
    role = (role or "").strip().lower()
    if role not in PANEL_ROLE_VALUES:
        raise ValueError(
            f"Rol no válido: {role!r}. Valores permitidos: {', '.join(PANEL_ROLE_VALUES)}."
        )
    validate_password(password or "")
    if await get_panel_user_by_username(session, username) is not None:
        raise ValueError("Ya existe un usuario con ese nombre.")
    now = utcnow()
    user = PanelUser(
        username=username,
        display_name=(display_name or "").strip()[:255] or username,
        password_hash=hash_password(password),
        role=role,
        is_active=True,
        created_at=now,
        updated_at=now,
    )
    session.add(user)
    await session.commit()
    await session.refresh(user)
    return user


async def set_panel_user_active(session: AsyncSession, user_id: int, active: bool) -> PanelUser:
    user = await session.get(PanelUser, user_id)
    if user is None:
        raise PanelUserNotFoundError(f"No existe el usuario #{user_id}.")
    if user.is_active != active:
        user.is_active = active
        user.updated_at = utcnow()
        await session.commit()
    return user


async def reset_panel_user_password(session: AsyncSession, user_id: int, new_password: str) -> PanelUser:
    user = await session.get(PanelUser, user_id)
    if user is None:
        raise PanelUserNotFoundError(f"No existe el usuario #{user_id}.")
    validate_password(new_password or "")
    user.password_hash = hash_password(new_password)
    user.updated_at = utcnow()
    await session.commit()
    return user


async def change_panel_user_password(
    session: AsyncSession,
    user_id: int,
    current_password: str,
    new_password: str,
) -> PanelUser:
    user = await session.get(PanelUser, user_id)
    if user is None:
        raise PanelUserNotFoundError(f"No existe el usuario #{user_id}.")
    if not user.is_active:
        raise PermissionDeniedError("Tu cuenta está desactivada.")
    if not verify_password(current_password or "", user.password_hash):
        raise PermissionDeniedError("La contraseña actual no es correcta.")
    validate_password(new_password or "")
    user.password_hash = hash_password(new_password)
    user.updated_at = utcnow()
    await session.commit()
    return user


# ---------------------------------------------------------------------------
# Tickets
# ---------------------------------------------------------------------------

def _with_relations() -> Select[tuple[Ticket]]:
    return (
        select(Ticket)
        .options(selectinload(Ticket.notes), selectinload(Ticket.attachments))
        .execution_options(populate_existing=True)
    )


async def get_ticket(session: AsyncSession, ticket_id: int) -> Ticket | None:
    result = await session.execute(_with_relations().where(Ticket.id == ticket_id))
    return result.scalar_one_or_none()


def _apply_filters(
    stmt: Select[Any],
    *,
    status: str | None = None,
    priority: str | None = None,
    category: str | None = None,
    open_only: bool = False,
    author_id: int | None = None,
) -> Select[Any]:
    if status:
        stmt = stmt.where(Ticket.status == status)
    elif open_only:
        stmt = stmt.where(Ticket.status.in_([TicketStatus.ABIERTO.value, TicketStatus.EN_CURSO.value]))
    if priority:
        stmt = stmt.where(Ticket.priority == priority)
    if category:
        stmt = stmt.where(Ticket.category == category)
    if author_id is not None:
        stmt = stmt.where(Ticket.author_id == author_id)
    return stmt


async def list_tickets(
    session: AsyncSession,
    *,
    status: str | None = None,
    priority: str | None = None,
    category: str | None = None,
    open_only: bool = False,
    author_id: int | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[Ticket]:
    stmt = _apply_filters(
        select(Ticket),
        status=status,
        priority=priority,
        category=category,
        open_only=open_only,
        author_id=author_id,
    )
    stmt = stmt.order_by(Ticket.created_at.desc(), Ticket.id.desc()).limit(limit).offset(offset)
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def count_tickets(
    session: AsyncSession,
    *,
    status: str | None = None,
    priority: str | None = None,
    category: str | None = None,
    open_only: bool = False,
    author_id: int | None = None,
) -> int:
    stmt = _apply_filters(
        select(func.count(Ticket.id)),
        status=status,
        priority=priority,
        category=category,
        open_only=open_only,
        author_id=author_id,
    )
    result = await session.execute(stmt)
    return int(result.scalar_one() or 0)


async def count_by_status(session: AsyncSession) -> dict[str, int]:
    counts = {status: 0 for status in STATUS_VALUES}
    result = await session.execute(select(Ticket.status, func.count(Ticket.id)).group_by(Ticket.status))
    for status, total in result.all():
        counts[status] = int(total)
    return counts


async def create_ticket(
    session: AsyncSession,
    *,
    author_id: int,
    author_name: str,
    author_username: str | None = None,
    description: str,
    category: str,
    priority: str,
    source_chat_id: int | None = None,
    source_chat_title: str | None = None,
    source_chat_type: str | None = None,
    attachment: dict[str, Any] | None = None,
) -> Ticket:
    description = (description or "").strip()
    if not description:
        raise ValueError("La descripción no puede estar vacía.")
    category = (category or "").strip().lower()
    if category not in settings.category_list:
        raise ValueError(f"Categoría no válida: {category!r}.")
    priority = (priority or "").strip().lower()
    if priority not in PRIORITY_VALUES:
        raise ValueError(f"Prioridad no válida: {priority!r}.")
    if attachment is not None and not attachment.get("file_id"):
        attachment = None

    now = utcnow()
    ticket = Ticket(
        author_id=author_id,
        author_username=(author_username or None),
        author_name=author_name or "",
        source_chat_id=source_chat_id,
        source_chat_title=source_chat_title,
        source_chat_type=source_chat_type,
        description=description[:4000],
        category=category,
        priority=priority,
        status=TicketStatus.ABIERTO.value,
        created_at=now,
        updated_at=now,
    )
    ticket.notes.append(
        TicketNote(
            author_id=author_id,
            author_name=author_name or "Sistema",
            kind="evento",
            text="Ticket creado.",
            created_at=now,
        )
    )
    if attachment:
        ticket.attachments.append(
            Attachment(
                file_id=str(attachment["file_id"]),
                file_unique_id=attachment.get("file_unique_id"),
                file_path=attachment.get("file_path"),
                mime_type=attachment.get("mime_type") or "image/jpeg",
                created_at=now,
            )
        )
    session.add(ticket)
    await session.commit()
    created = await get_ticket(session, ticket.id)
    if created is None:  # pragma: no cover
        raise ServiceError("No se pudo recuperar el ticket recién creado.")
    return created


async def _get_ticket_or_raise(session: AsyncSession, ticket_id: int) -> Ticket:
    ticket = await session.get(Ticket, ticket_id)
    if ticket is None:
        raise TicketNotFoundError(f"No existe el ticket #{ticket_id}.")
    return ticket


def _add_event(
    session: AsyncSession,
    ticket: Ticket,
    text: str,
    actor_id: int | None,
    actor_name: str,
    now: datetime,
) -> None:
    session.add(
        TicketNote(
            ticket_id=ticket.id,
            author_id=actor_id,
            author_name=actor_name or "Sistema",
            kind="evento",
            text=text,
            created_at=now,
        )
    )


async def _reload(session: AsyncSession, ticket_id: int) -> Ticket:
    ticket = await get_ticket(session, ticket_id)
    if ticket is None:  # pragma: no cover
        raise TicketNotFoundError(f"No existe el ticket #{ticket_id}.")
    return ticket


async def update_status(
    session: AsyncSession,
    ticket_id: int,
    new_status: str,
    *,
    actor_id: int | None = None,
    actor_name: str = "Sistema",
    actor_role: str | None = None,
    enforce_permissions: bool = True,
) -> Ticket:
    new_status = (new_status or "").strip().lower()
    if new_status not in STATUS_VALUES:
        raise ValueError(
            f"Estado no válido: {new_status!r}. Valores permitidos: {', '.join(STATUS_VALUES)}."
        )
    ticket = await _get_ticket_or_raise(session, ticket_id)

    if enforce_permissions:
        if new_status in (TicketStatus.RESUELTO.value, TicketStatus.CERRADO.value):
            allowed = await _actor_can_resolve(session, actor_id, actor_role)
        else:
            allowed = await _actor_can_manage(session, actor_id, actor_role)
        if not allowed:
            raise PermissionDeniedError("No tienes permisos para cambiar el estado del ticket.")

    if ticket.status == new_status:
        return await _reload(session, ticket.id)

    old_status = ticket.status
    now = utcnow()
    ticket.status = new_status
    ticket.updated_at = now
    if new_status in (TicketStatus.RESUELTO.value, TicketStatus.CERRADO.value):
        ticket.closed_at = now
    else:
        ticket.closed_at = None
    _add_event(
        session,
        ticket,
        f"Estado cambiado: {status_label(old_status)} → {status_label(new_status)}.",
        actor_id,
        actor_name,
        now,
    )
    await session.commit()
    return await _reload(session, ticket.id)


async def update_priority(
    session: AsyncSession,
    ticket_id: int,
    new_priority: str,
    *,
    actor_id: int | None = None,
    actor_name: str = "Sistema",
    actor_role: str | None = None,
    enforce_permissions: bool = True,
) -> Ticket:
    new_priority = (new_priority or "").strip().lower()
    if new_priority not in PRIORITY_VALUES:
        raise ValueError(
            f"Prioridad no válida: {new_priority!r}. Valores permitidos: {', '.join(PRIORITY_VALUES)}."
        )
    ticket = await _get_ticket_or_raise(session, ticket_id)

    if enforce_permissions and not await _actor_can_manage(session, actor_id, actor_role):
        raise PermissionDeniedError("No tienes permisos para cambiar la prioridad del ticket.")

    if ticket.priority == new_priority:
        return await _reload(session, ticket.id)

    old_priority = ticket.priority
    now = utcnow()
    ticket.priority = new_priority
    ticket.updated_at = now
    _add_event(
        session,
        ticket,
        f"Prioridad cambiada: {priority_label(old_priority)} → {priority_label(new_priority)}.",
        actor_id,
        actor_name,
        now,
    )
    await session.commit()
    return await _reload(session, ticket.id)


async def assign_ticket(
    session: AsyncSession,
    ticket_id: int,
    assignee_id: int | None,
    assignee_name: str | None = None,
    *,
    actor_id: int | None = None,
    actor_name: str = "Sistema",
    actor_role: str | None = None,
    enforce_permissions: bool = True,
) -> Ticket:
    ticket = await _get_ticket_or_raise(session, ticket_id)

    if enforce_permissions and not await _actor_can_manage(session, actor_id, actor_role):
        raise PermissionDeniedError("No tienes permisos para asignar el ticket.")

    if assignee_id is not None and assignee_id <= 0:
        raise ValueError("ID de responsable inválido.")

    if assignee_id is None:
        new_name: str | None = None
    else:
        new_name = (assignee_name or "").strip() or None
    if ticket.assignee_id == assignee_id and ticket.assignee_name == new_name:
        return await _reload(session, ticket.id)

    now = utcnow()
    ticket.assignee_id = assignee_id
    ticket.assignee_name = new_name
    ticket.updated_at = now
    if assignee_id is None:
        text = "Ticket sin responsable asignado."
    else:
        target = ticket.assignee_name or str(assignee_id)
        text = f"Ticket asignado a {target}."
    _add_event(session, ticket, text, actor_id, actor_name, now)
    await session.commit()
    return await _reload(session, ticket.id)


async def add_note(
    session: AsyncSession,
    ticket_id: int,
    text: str,
    *,
    actor_id: int | None = None,
    actor_name: str = "Sistema",
    actor_role: str | None = None,
    enforce_permissions: bool = True,
) -> Ticket:
    text = (text or "").strip()
    if not text:
        raise ValueError("La nota no puede estar vacía.")
    ticket = await _get_ticket_or_raise(session, ticket_id)

    if enforce_permissions and not await _actor_can_manage(session, actor_id, actor_role):
        raise PermissionDeniedError("No tienes permisos para añadir notas al ticket.")

    now = utcnow()
    session.add(
        TicketNote(
            ticket_id=ticket.id,
            author_id=actor_id,
            author_name=actor_name or "Sistema",
            kind="nota",
            text=text[:4000],
            created_at=now,
        )
    )
    ticket.updated_at = now
    await session.commit()
    return await _reload(session, ticket.id)


async def set_channel_message_id(session: AsyncSession, ticket_id: int, message_id: int) -> None:
    ticket = await session.get(Ticket, ticket_id)
    if ticket is None:
        return
    ticket.channel_message_id = message_id
    await session.commit()
