"""Teclados inline del bot."""
from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.models import (
    PRIORITY_LABELS,
    STATUS_LABELS,
    Ticket,
    TicketPriority,
    TicketStatus,
    category_label,
)


def dm_report_keyboard(bot_username: str, chat_id: int) -> InlineKeyboardMarkup:
    """Botón de deep-link para abrir el reporte por privado conservando el chat de origen."""
    url = f"https://t.me/{bot_username}?start=report_{chat_id}"
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="📝 Abrir reporte por privado", url=url)]]
    )


def categories_keyboard(categories: list[str]) -> InlineKeyboardMarkup:
    buttons = [
        InlineKeyboardButton(text=category_label(cat), callback_data=f"rep:cat:{cat}")
        for cat in categories
    ]
    rows = [buttons[i : i + 2] for i in range(0, len(buttons), 2)]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def priorities_keyboard() -> InlineKeyboardMarkup:
    buttons = [
        InlineKeyboardButton(text=PRIORITY_LABELS[p.value], callback_data=f"rep:pri:{p.value}")
        for p in TicketPriority
    ]
    rows = [buttons[i : i + 2] for i in range(0, len(buttons), 2)]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def photo_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="⏭️ Omitir foto", callback_data="rep:skip_photo")]]
    )


def confirm_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ Confirmar y crear", callback_data="rep:confirm"),
                InlineKeyboardButton(text="❌ Cancelar", callback_data="rep:cancel"),
            ]
        ]
    )


def tickets_list_keyboard(tickets: list[Ticket]) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for ticket in tickets:
        desc = " ".join((ticket.description or "").split())
        if len(desc) > 30:
            desc = desc[:29] + "…"
        priority = PRIORITY_LABELS.get(ticket.priority, ticket.priority)
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"#{ticket.id} · {priority} · {desc}",
                    callback_data=f"mgr:view:{ticket.id}",
                )
            ]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def ticket_manage_keyboard(ticket: Ticket) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []

    status_buttons = []
    for status in TicketStatus:
        mark = "✓ " if status.value == ticket.status else ""
        status_buttons.append(
            InlineKeyboardButton(
                text=f"{mark}{STATUS_LABELS[status.value]}",
                callback_data=f"mgr:status:{ticket.id}:{status.value}",
            )
        )
    rows.append(status_buttons[:2])
    rows.append(status_buttons[2:])

    priority_buttons = []
    for priority in TicketPriority:
        mark = "✓ " if priority.value == ticket.priority else ""
        priority_buttons.append(
            InlineKeyboardButton(
                text=f"{mark}{PRIORITY_LABELS[priority.value]}",
                callback_data=f"mgr:pri:{ticket.id}:{priority.value}",
            )
        )
    rows.append(priority_buttons)

    rows.append(
        [
            InlineKeyboardButton(text="📝 Añadir nota", callback_data=f"mgr:note:{ticket.id}"),
            InlineKeyboardButton(text="🙋 Asignarme", callback_data=f"mgr:assign:{ticket.id}"),
        ]
    )
    rows.append([InlineKeyboardButton(text="◀️ Volver a la lista", callback_data="mgr:list")])
    return InlineKeyboardMarkup(inline_keyboard=rows)
