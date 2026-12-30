"""Formateo y publicación de tickets en Telegram (canal de incidencias)."""
from __future__ import annotations

import html
import logging

from aiogram import Bot
from aiogram.enums import ParseMode

from app.config import settings
from app.models import (
    PRIORITY_EMOJI,
    STATUS_EMOJI,
    Ticket,
    category_label,
    format_datetime,
    priority_label,
    status_label,
)

logger = logging.getLogger(__name__)

MAX_TELEGRAM_LEN = 4000


def _truncate(text: str, limit: int = MAX_TELEGRAM_LEN) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


def ticket_channel_text(ticket: Ticket) -> str:
    """Resumen HTML del ticket para el canal de incidencias (y para el panel de detalle en el bot)."""
    author = ticket.author_name or "Sin nombre"
    if ticket.author_username:
        author += f" (@{ticket.author_username})"

    origin = html.escape(ticket.source_chat_title or "Chat privado")
    if ticket.source_chat_id is not None:
        origin_line = f"<b>Origen:</b> {origin} (<code>{ticket.source_chat_id}</code>)"
    else:
        origin_line = f"<b>Origen:</b> {origin}"

    lines: list[str] = [
        f"🎫 <b>Ticket #{ticket.id}</b>",
        f"<b>Categoría:</b> {html.escape(category_label(ticket.category))}",
        f"<b>Prioridad:</b> {PRIORITY_EMOJI.get(ticket.priority, '')} {html.escape(priority_label(ticket.priority))}",
        f"<b>Estado:</b> {STATUS_EMOJI.get(ticket.status, '')} {html.escape(status_label(ticket.status))}",
        origin_line,
        f"<b>Autor:</b> {html.escape(author)} (<code>{ticket.author_id}</code>)",
    ]

    if ticket.assignee_id is not None:
        assignee = ticket.assignee_name or ""
        if assignee:
            lines.append(f"<b>Responsable:</b> {html.escape(assignee)} (<code>{ticket.assignee_id}</code>)")
        else:
            lines.append(f"<b>Responsable:</b> <code>{ticket.assignee_id}</code>")

    lines.append(f"<b>Creado:</b> {format_datetime(ticket.created_at)}")
    if ticket.closed_at is not None:
        lines.append(f"<b>Cerrado:</b> {format_datetime(ticket.closed_at)}")

    description = ticket.description or ""
    if len(description) > 1500:
        description = description[:1499] + "…"
    lines.append(f"<b>Descripción:</b>\n{html.escape(description)}")

    attachments = list(ticket.attachments or [])
    if attachments:
        if any(a.file_path for a in attachments):
            lines.append("📷 <b>Foto adjunta:</b> sí")
        else:
            lines.append("📷 <b>Foto adjunta:</b> sí (sin copia local)")
    else:
        lines.append("📷 <b>Foto adjunta:</b> no")

    if settings.public_url:
        lines.append(f'🔗 <a href="{settings.public_url}/tickets/{ticket.id}">Ver en el panel</a>')

    return _truncate("\n".join(lines))


def ticket_detail_text(ticket: Ticket) -> str:
    """Detalle del ticket para gestores: resumen + últimos movimientos."""
    lines = [ticket_channel_text(ticket)]
    notes = list(ticket.notes or [])
    if notes:
        lines.append("")
        lines.append("🕘 <b>Últimos movimientos</b>")
        for note in notes[-6:]:
            if note.kind == "nota":
                prefix = "📝 <b>Nota</b>"
            else:
                prefix = "•"
            who = html.escape(note.author_name or "Sistema")
            text = html.escape((note.text or "")[:300])
            lines.append(f"{prefix} ({format_datetime(note.created_at)}, {who}): {text}")
    return _truncate("\n".join(lines), 3900)


def ticket_brief_line(ticket: Ticket) -> str:
    """Línea resumida de un ticket para listados en el bot."""
    desc = " ".join((ticket.description or "").split())
    if len(desc) > 60:
        desc = desc[:59] + "…"
    return (
        f"<b>#{ticket.id}</b> · {STATUS_EMOJI.get(ticket.status, '')} {html.escape(status_label(ticket.status))} · "
        f"{PRIORITY_EMOJI.get(ticket.priority, '')} {html.escape(priority_label(ticket.priority))} · "
        f"{html.escape(category_label(ticket.category))}\n{html.escape(desc)}"
    )


async def publish_to_channel(bot: Bot, ticket: Ticket) -> int | None:
    """Publica el resumen del ticket en el canal configurado. Devuelve el message_id o None."""
    channel_id = settings.channel_id
    if channel_id is None:
        logger.warning(
            "INCIDENTS_CHANNEL_ID no está configurado o no es válido; el ticket #%s no se publicará en el canal.",
            ticket.id,
        )
        return None
    try:
        sent = await bot.send_message(
            chat_id=channel_id,
            text=ticket_channel_text(ticket),
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
        )
        return sent.message_id
    except Exception:
        logger.exception("No se pudo publicar el ticket #%s en el canal %s", ticket.id, channel_id)
        return None


async def update_channel_message(bot: Bot | None, ticket: Ticket) -> None:
    """Actualiza el mensaje del ticket en el canal si existe. Nunca lanza excepción."""
    channel_id = settings.channel_id
    if channel_id is None or not ticket.channel_message_id:
        return

    own_bot = False
    if bot is None:
        if not settings.bot_token:
            return
        bot = Bot(token=settings.bot_token)
        own_bot = True
    try:
        await bot.edit_message_text(
            chat_id=channel_id,
            message_id=ticket.channel_message_id,
            text=ticket_channel_text(ticket),
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
        )
    except Exception as exc:  # incluye "message is not modified"
        logger.warning("No se pudo actualizar el mensaje del canal para el ticket #%s: %s", ticket.id, exc)
    finally:
        if own_bot:
            try:
                await bot.session.close()
            except Exception:  # pragma: no cover
                pass
