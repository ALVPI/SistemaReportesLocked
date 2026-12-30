"""Modelos SQLAlchemy y constantes de dominio (estados, prioridades, categorías, roles)."""
from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def format_datetime(dt: datetime | None) -> str:
    """Formatea una fecha (asumida UTC si es naive) como dd/mm/aaaa hh:mm UTC."""
    if dt is None:
        return "—"
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%d/%m/%Y %H:%M UTC")


class TicketStatus(str, Enum):
    ABIERTO = "abierto"
    EN_CURSO = "en_curso"
    RESUELTO = "resuelto"
    CERRADO = "cerrado"


class TicketPriority(str, Enum):
    BAJA = "baja"
    MEDIA = "media"
    ALTA = "alta"
    CRITICA = "critica"


class Role(str, Enum):
    ADMIN = "admin"
    TEAM_LEADER = "team_leader"
    ZONE_LEADER = "zone_leader"
    USER = "user"


STATUS_VALUES: list[str] = [s.value for s in TicketStatus]
PRIORITY_VALUES: list[str] = [p.value for p in TicketPriority]
ROLE_VALUES: list[str] = [r.value for r in Role]
MANAGER_ROLE_VALUES: set[str] = {Role.ADMIN.value, Role.TEAM_LEADER.value, Role.ZONE_LEADER.value}
# Roles disponibles para usuarios del panel web (todos son gestores de tickets).
PANEL_ROLE_VALUES: list[str] = [Role.ADMIN.value, Role.TEAM_LEADER.value, Role.ZONE_LEADER.value]

STATUS_LABELS: dict[str, str] = {
    TicketStatus.ABIERTO.value: "Abierto",
    TicketStatus.EN_CURSO.value: "En curso",
    TicketStatus.RESUELTO.value: "Resuelto",
    TicketStatus.CERRADO.value: "Cerrado",
}

PRIORITY_LABELS: dict[str, str] = {
    TicketPriority.BAJA.value: "Baja",
    TicketPriority.MEDIA.value: "Media",
    TicketPriority.ALTA.value: "Alta",
    TicketPriority.CRITICA.value: "Crítica",
}

CATEGORY_LABELS: dict[str, str] = {
    "tecnica": "Técnica",
    "contenido": "Contenido",
    "usuario": "Usuario",
    "otra": "Otra",
}

ROLE_LABELS: dict[str, str] = {
    Role.ADMIN.value: "Administrador",
    Role.TEAM_LEADER.value: "Líder de equipo",
    Role.ZONE_LEADER.value: "Líder de zona",
    Role.USER.value: "Usuario",
}

STATUS_EMOJI: dict[str, str] = {
    TicketStatus.ABIERTO.value: "🆕",
    TicketStatus.EN_CURSO.value: "🛠️",
    TicketStatus.RESUELTO.value: "✅",
    TicketStatus.CERRADO.value: "📁",
}

PRIORITY_EMOJI: dict[str, str] = {
    TicketPriority.BAJA.value: "🟢",
    TicketPriority.MEDIA.value: "🟡",
    TicketPriority.ALTA.value: "🟠",
    TicketPriority.CRITICA.value: "🔴",
}


def status_label(value: str | None) -> str:
    if not value:
        return "—"
    return STATUS_LABELS.get(value, value.replace("_", " ").capitalize())


def priority_label(value: str | None) -> str:
    if not value:
        return "—"
    return PRIORITY_LABELS.get(value, value.capitalize())


def category_label(value: str | None) -> str:
    if not value:
        return "—"
    return CATEGORY_LABELS.get(value, value.replace("_", " ").capitalize())


def role_label(value: str | None) -> str:
    if not value:
        return "—"
    return ROLE_LABELS.get(value, value)


class Base(DeclarativeBase):
    pass


class Ticket(Base):
    __tablename__ = "tickets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    author_id: Mapped[int] = mapped_column(BigInteger, index=True)
    author_username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    author_name: Mapped[str] = mapped_column(String(255), default="")

    # Chat donde se originó el reporte (grupo, canal o privado)
    source_chat_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    source_chat_title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    source_chat_type: Mapped[str | None] = mapped_column(String(32), nullable=True)

    description: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(64), default="otra")
    priority: Mapped[str] = mapped_column(String(16), default=TicketPriority.MEDIA.value)
    status: Mapped[str] = mapped_column(String(16), default=TicketStatus.ABIERTO.value, index=True)

    assignee_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    assignee_name: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # Mensaje publicado en el canal de incidencias (para actualizarlo después)
    channel_message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    notes: Mapped[list["TicketNote"]] = relationship(
        back_populates="ticket",
        cascade="all, delete-orphan",
        order_by="TicketNote.id",
    )
    attachments: Mapped[list["Attachment"]] = relationship(
        back_populates="ticket",
        cascade="all, delete-orphan",
        order_by="Attachment.id",
    )

    @property
    def author_display(self) -> str:
        name = self.author_name or "Sin nombre"
        if self.author_username:
            return f"{name} (@{self.author_username})"
        return name

    @property
    def assignee_display(self) -> str | None:
        if self.assignee_id is None:
            return None
        if self.assignee_name:
            return f"{self.assignee_name} ({self.assignee_id})"
        return str(self.assignee_id)

    @property
    def short_description(self) -> str:
        text = " ".join((self.description or "").split())
        if len(text) > 80:
            return text[:79] + "…"
        return text


class TicketNote(Base):
    """Nota de seguimiento o evento del historial de un ticket."""

    __tablename__ = "ticket_notes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("tickets.id", ondelete="CASCADE"), index=True)
    author_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    author_name: Mapped[str] = mapped_column(String(255), default="Sistema")
    kind: Mapped[str] = mapped_column(String(16), default="nota")  # "nota" | "evento"
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    ticket: Mapped["Ticket"] = relationship(back_populates="notes")


class Attachment(Base):
    """Adjunto (foto) asociado a un ticket."""

    __tablename__ = "attachments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("tickets.id", ondelete="CASCADE"), index=True)
    file_id: Mapped[str] = mapped_column(String(255))
    file_unique_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # Nombre de fichero relativo a UPLOAD_DIR (None si no se pudo descargar)
    file_path: Mapped[str | None] = mapped_column(String(255), nullable=True)
    mime_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    ticket: Mapped["Ticket"] = relationship(back_populates="attachments")


class UserRole(Base):
    """Rol de un usuario de Telegram en el sistema."""

    __tablename__ = "user_roles"

    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    role: Mapped[str] = mapped_column(String(32), default=Role.USER.value)
    username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PanelUser(Base):
    """Usuario con acceso al panel web (autenticación por usuario y contraseña)."""

    __tablename__ = "panel_users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(255), default="")
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(32), default=Role.ZONE_LEADER.value)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    @property
    def display_label(self) -> str:
        return self.display_name or self.username
