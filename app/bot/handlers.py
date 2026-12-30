"""Handlers del bot de Telegram: reporte por DM (FSM) y gestión de tickets."""
from __future__ import annotations

import html
import logging
from uuid import uuid4

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from app import notify, services
from app.bot import keyboards
from app.config import settings
from app.db import SessionLocal
from app.models import (
    PRIORITY_EMOJI,
    PRIORITY_LABELS,
    PRIORITY_VALUES,
    ROLE_LABELS,
    ROLE_VALUES,
    STATUS_VALUES,
    Ticket,
    category_label,
    priority_label,
    status_label,
)

logger = logging.getLogger(__name__)

router = Router(name="incidencias")

NO_PERMISSION = (
    "⛔ No tienes permisos para gestionar tickets.\n"
    "Pide a un administrador que te asigne un rol con <code>/rol &lt;tu_id&gt; &lt;rol&gt;</code>."
)

HELP_TEXT = (
    "📖 <b>Comandos disponibles</b>\n\n"
    "<b>Cualquier usuario</b>\n"
    "/reportar (o /incidencia) — Crear una incidencia (se completa por privado)\n"
    "/cancelar — Cancelar la operación en curso\n"
    "/ayuda — Mostrar esta ayuda\n"
    "/miid — Ver mi ID de usuario y del chat\n\n"
    "<b>Gestión (admin, team_leader, zone_leader) — solo por privado</b>\n"
    "/tickets — Listar tickets abiertos\n"
    "/ticket &lt;id&gt; — Ver detalle y botones de gestión\n"
    "/estado &lt;id&gt; &lt;estado&gt; — Cambiar estado (abierto, en_curso, resuelto, cerrado)\n"
    "/prioridad &lt;id&gt; &lt;prioridad&gt; — Cambiar prioridad (baja, media, alta, critica)\n"
    "/nota &lt;id&gt; &lt;texto&gt; — Añadir nota de seguimiento\n"
    "/asignarme &lt;id&gt; — Asignarse el ticket\n"
    "/resolver &lt;id&gt; — Marcar como resuelto\n"
    "/cerrar &lt;id&gt; — Cerrar el ticket\n\n"
    "<b>Solo administradores</b>\n"
    "/rol &lt;user_id&gt; &lt;admin|team_leader|zone_leader|user&gt; — Asignar rol"
)


class ReportForm(StatesGroup):
    category = State()
    priority = State()
    description = State()
    photo = State()
    confirm = State()


class AdminForm(StatesGroup):
    note = State()


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------

def _commands_help(chat_type: str) -> str:
    if chat_type != "private":
        return (
            "📖 Para reportar una incidencia usa <b>/reportar</b> y te guiaré por privado.\n"
            "El resto de comandos están disponibles en el chat privado conmigo."
        )
    return HELP_TEXT


async def _private_only(message: Message) -> bool:
    if message.chat.type != "private":
        await message.reply("🔒 La gestión de tickets se realiza por mensaje privado con el bot.")
        return False
    return True


def _parse_positive_int(raw: str) -> int | None:
    try:
        value = int(raw.lstrip("#"))
    except (ValueError, AttributeError):
        return None
    return value if value > 0 else None


def _build_ticket_list(tickets: list[Ticket], total: int) -> tuple[str, object]:
    lines = [f"📂 <b>Tickets abiertos</b> (mostrando {len(tickets)} de {total})"]
    for ticket in tickets:
        lines.append("")
        lines.append(notify.ticket_brief_line(ticket))
    text = "\n".join(lines)
    if len(text) > 3900:
        text = text[:3890] + "…"
    return text, keyboards.tickets_list_keyboard(tickets)


async def _edit_or_ignore(message: Message, text: str, reply_markup=None) -> None:
    try:
        await message.edit_text(text, reply_markup=reply_markup)
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc):
            logger.warning("No se pudo editar el mensaje: %s", exc)


# ---------------------------------------------------------------------------
# Comandos generales
# ---------------------------------------------------------------------------

@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext, bot: Bot) -> None:
    payload = ""
    if message.text:
        parts = message.text.split(maxsplit=1)
        if len(parts) > 1:
            payload = parts[1].strip()

    if message.chat.type != "private":
        if payload.startswith("report"):
            # No debería ocurrir (el deep-link abre el privado), pero por si acaso
            await message.reply("Para crear una incidencia, abre el chat privado conmigo y usa /reportar.")
            return
        await message.reply(
            "👋 ¡Hola! Para reportar una incidencia usa <b>/reportar</b> y te guiaré por privado."
        )
        return

    if payload.startswith("report"):
        origin_chat_id: int | None = None
        rest = payload[len("report") :].lstrip("_")
        if rest:
            try:
                origin_chat_id = int(rest)
            except ValueError:
                origin_chat_id = None
        await state.clear()
        await _begin_report(message, state, bot, origin_chat_id)
        return

    await state.clear()
    name = html.escape(message.from_user.first_name or "") if message.from_user else ""
    greeting = f"👋 ¡Hola{', ' + name if name else ''}!" if name else "👋 ¡Hola!"
    await message.answer(
        f"{greeting}\n\n"
        "Soy el bot de incidencias. Para crear una incidencia usa <b>/reportar</b>.\n"
        "También puedes usar /reportar desde un grupo: te pediré que abras el privado y te guiaré paso a paso.\n\n"
        + HELP_TEXT
    )


@router.message(Command("ayuda", "help", "comandos"))
async def cmd_help(message: Message) -> None:
    await message.answer(_commands_help(message.chat.type))


@router.message(Command("miid", "id"))
async def cmd_my_id(message: Message) -> None:
    lines = [f"<b>Chat ID:</b> <code>{message.chat.id}</code>"]
    if message.from_user:
        lines.insert(0, f"<b>Tu ID de usuario:</b> <code>{message.from_user.id}</code>")
    await message.answer("\n".join(lines))


@router.message(Command("cancelar", "cancel"))
async def cmd_cancel(message: Message, state: FSMContext) -> None:
    current = await state.get_state()
    if current is None:
        if message.chat.type == "private":
            await message.answer("No hay ninguna operación en curso. Usa /reportar para crear una incidencia.")
        return
    await state.clear()
    await message.answer("❌ Operación cancelada. Puedes empezar de nuevo con /reportar.")


# ---------------------------------------------------------------------------
# Flujo de reporte (FSM)
# ---------------------------------------------------------------------------

async def _begin_report(message: Message, state: FSMContext, bot: Bot, origin_chat_id: int | None) -> None:
    if origin_chat_id is None or origin_chat_id == message.chat.id:
        origin = {
            "origin_chat_id": message.chat.id,
            "origin_chat_title": "Chat privado",
            "origin_chat_type": "private",
        }
    else:
        title: str | None = None
        chat_type: str | None = None
        try:
            chat = await bot.get_chat(origin_chat_id)
            chat_type = chat.type
            title = getattr(chat, "title", None) or getattr(chat, "full_name", None)
        except Exception:
            logger.warning("No se pudo obtener información del chat de origen %s", origin_chat_id)
        origin = {
            "origin_chat_id": origin_chat_id,
            "origin_chat_title": title or f"Chat {origin_chat_id}",
            "origin_chat_type": chat_type or "group",
        }

    await state.set_data(
        {
            **origin,
            "category": None,
            "priority": None,
            "description": None,
            "photo_file_id": None,
            "photo_unique_id": None,
        }
    )
    await state.set_state(ReportForm.category)
    await message.answer(
        "📝 <b>Nueva incidencia</b>\n\n"
        "Paso 1/4 · Selecciona la <b>categoría</b>:",
        reply_markup=keyboards.categories_keyboard(settings.category_list),
    )


@router.message(Command("reportar", "incidencia"))
async def cmd_reportar(message: Message, state: FSMContext, bot: Bot) -> None:
    if message.chat.type != "private":
        me = await bot.me()
        username = me.username or ""
        if username:
            await message.reply(
                "Para crear una incidencia, ábreme un <b>mensaje privado</b>. "
                "Pulsa el botón y te guiaré paso a paso:",
                reply_markup=keyboards.dm_report_keyboard(username, message.chat.id),
                disable_web_page_preview=True,
            )
        else:  # pragma: no cover
            await message.reply("Para crear una incidencia, escríbeme por privado y usa /reportar.")
        return

    await state.clear()
    await _begin_report(message, state, bot, None)


def _report_summary(data: dict) -> str:
    category = data.get("category") or ""
    priority = data.get("priority") or ""
    origin = data.get("origin_chat_title") or "Chat privado"
    description = html.escape(data.get("description") or "")
    has_photo = bool(data.get("photo_file_id"))
    return (
        "📋 <b>Resumen de la incidencia</b>\n\n"
        f"<b>Categoría:</b> {html.escape(category_label(category))}\n"
        f"<b>Prioridad:</b> {PRIORITY_EMOJI.get(priority, '')} {html.escape(priority_label(priority))}\n"
        f"<b>Origen:</b> {html.escape(str(origin))}\n"
        f"<b>Descripción:</b>\n{description}\n\n"
        f"📷 <b>Foto:</b> {'adjunta' if has_photo else 'no adjunta'}\n\n"
        "¿Confirmas la creación del ticket?"
    )


@router.callback_query(F.data.startswith("rep:cat:"))
async def cb_report_category(callback: CallbackQuery, state: FSMContext) -> None:
    if await state.get_state() != ReportForm.category.state:
        await callback.answer(
            "Esta selección ya no está activa. Usa /reportar para empezar de nuevo.", show_alert=True
        )
        return
    category = (callback.data or "").split(":", 2)[2]
    if category not in settings.category_list:
        await callback.answer("Categoría no válida.", show_alert=True)
        return
    await state.update_data(category=category)
    await state.set_state(ReportForm.priority)
    if callback.message:
        await _edit_or_ignore(
            callback.message,
            "✅ Categoría: <b>" + html.escape(category_label(category)) + "</b>\n\n"
            "Paso 2/4 · Selecciona la <b>prioridad</b>:",
            keyboards.priorities_keyboard(),
        )
    await callback.answer()


@router.callback_query(F.data.startswith("rep:pri:"))
async def cb_report_priority(callback: CallbackQuery, state: FSMContext) -> None:
    if await state.get_state() != ReportForm.priority.state:
        await callback.answer(
            "Esta selección ya no está activa. Usa /reportar para empezar de nuevo.", show_alert=True
        )
        return
    priority = (callback.data or "").split(":", 2)[2]
    if priority not in PRIORITY_VALUES:
        await callback.answer("Prioridad no válida.", show_alert=True)
        return
    await state.update_data(priority=priority)
    await state.set_state(ReportForm.description)
    if callback.message:
        await _edit_or_ignore(
            callback.message,
            f"✅ Prioridad: <b>{html.escape(priority_label(priority))}</b>\n\n"
            "Paso 3/4 · Escribe una <b>descripción</b> de la incidencia "
            "(entre 10 y 2000 caracteres):",
            reply_markup=None,
        )
    await callback.answer()


@router.message(ReportForm.description)
async def msg_report_description(message: Message, state: FSMContext) -> None:
    text = (message.text or "").strip()
    if not text:
        await message.answer("Por favor, envía la descripción como mensaje de texto.")
        return
    if len(text) < 10:
        await message.answer("La descripción es demasiado corta. Escribe al menos 10 caracteres.")
        return
    if len(text) > 2000:
        text = text[:2000]
    await state.update_data(description=text)
    await state.set_state(ReportForm.photo)
    await message.answer(
        "✅ Descripción guardada.\n\n"
        "Paso 4/4 · ¿Quieres adjuntar una <b>foto</b>?\n"
        "Envía la foto como imagen o pulsa «Omitir foto».",
        reply_markup=keyboards.photo_keyboard(),
    )


@router.message(ReportForm.photo, F.photo)
async def msg_report_photo(message: Message, state: FSMContext) -> None:
    if not message.photo:
        return
    photo = message.photo[-1]
    data = await state.get_data()
    data["photo_file_id"] = photo.file_id
    data["photo_unique_id"] = photo.file_unique_id
    await state.set_data(data)
    await state.set_state(ReportForm.confirm)
    await message.answer("✅ Foto recibida.")
    await message.answer(_report_summary(data), reply_markup=keyboards.confirm_keyboard())


@router.message(ReportForm.photo)
async def msg_report_photo_other(message: Message, state: FSMContext) -> None:
    if message.text and message.text.strip().lower() in {"omitir", "/omitir"}:
        data = await state.get_data()
        data["photo_file_id"] = None
        data["photo_unique_id"] = None
        await state.set_data(data)
        await state.set_state(ReportForm.confirm)
        await message.answer(_report_summary(data), reply_markup=keyboards.confirm_keyboard())
        return
    await message.answer(
        "Envía una foto como imagen o pulsa «Omitir foto».",
        reply_markup=keyboards.photo_keyboard(),
    )


@router.callback_query(F.data == "rep:skip_photo")
async def cb_report_skip_photo(callback: CallbackQuery, state: FSMContext) -> None:
    if await state.get_state() != ReportForm.photo.state:
        await callback.answer(
            "Esta selección ya no está activa. Usa /reportar para empezar de nuevo.", show_alert=True
        )
        return
    data = await state.get_data()
    data["photo_file_id"] = None
    data["photo_unique_id"] = None
    await state.set_data(data)
    await state.set_state(ReportForm.confirm)
    if callback.message:
        await _edit_or_ignore(callback.message, _report_summary(data), keyboards.confirm_keyboard())
    await callback.answer()


@router.callback_query(F.data == "rep:cancel")
async def cb_report_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    current = await state.get_state()
    report_states = {
        ReportForm.category.state,
        ReportForm.priority.state,
        ReportForm.description.state,
        ReportForm.photo.state,
        ReportForm.confirm.state,
    }
    if current not in report_states:
        await callback.answer("No hay ningún reporte activo.", show_alert=True)
        return
    await state.clear()
    if callback.message:
        await _edit_or_ignore(callback.message, "❌ Reporte cancelado. Puedes iniciar otro con /reportar.")
    await callback.answer()


@router.callback_query(F.data == "rep:confirm")
async def cb_report_confirm(callback: CallbackQuery, state: FSMContext, bot: Bot) -> None:
    if await state.get_state() != ReportForm.confirm.state:
        await callback.answer(
            "Este reporte ya no está activo. Usa /reportar para empezar de nuevo.", show_alert=True
        )
        return
    if callback.from_user is None or callback.message is None:  # pragma: no cover
        await callback.answer()
        return

    user = callback.from_user
    data = await state.get_data()
    category = data.get("category")
    priority = data.get("priority")
    description = data.get("description")
    if not category or not priority or not description:
        await state.clear()
        await _edit_or_ignore(
            callback.message,
            "⚠️ Faltan datos del reporte y se ha cancelado. Usa /reportar para empezar de nuevo.",
        )
        await callback.answer()
        return

    await callback.answer("Creando ticket…")

    # Descargar la foto (si existe) a data/uploads
    attachment: dict | None = None
    photo_file_id = data.get("photo_file_id")
    if photo_file_id:
        filename = f"{uuid4().hex}.jpg"
        destination = settings.upload_path / filename
        try:
            destination.parent.mkdir(parents=True, exist_ok=True)
            await bot.download(photo_file_id, destination=destination)
            attachment = {
                "file_id": photo_file_id,
                "file_unique_id": data.get("photo_unique_id"),
                "file_path": filename,
                "mime_type": "image/jpeg",
            }
        except Exception:
            logger.exception("No se pudo descargar la foto del ticket; se guardará solo el file_id")
            try:
                destination.unlink(missing_ok=True)
            except OSError:
                pass
            attachment = {
                "file_id": photo_file_id,
                "file_unique_id": data.get("photo_unique_id"),
                "file_path": None,
                "mime_type": "image/jpeg",
            }

    try:
        async with SessionLocal() as session:
            ticket = await services.create_ticket(
                session,
                author_id=user.id,
                author_username=user.username,
                author_name=user.full_name,
                description=description,
                category=category,
                priority=priority,
                source_chat_id=data.get("origin_chat_id"),
                source_chat_title=data.get("origin_chat_title"),
                source_chat_type=data.get("origin_chat_type"),
                attachment=attachment,
            )
            logger.info("Ticket #%s creado por %s (%s)", ticket.id, user.id, user.username)
            channel_message_id = await notify.publish_to_channel(bot, ticket)
            if channel_message_id:
                await services.set_channel_message_id(session, ticket.id, channel_message_id)
    except Exception:
        logger.exception("Error al crear el ticket")
        await state.clear()
        await _edit_or_ignore(
            callback.message,
            "❌ No se pudo crear el ticket. Inténtalo de nuevo más tarde con /reportar.",
        )
        return

    await state.clear()

    text = (
        f"✅ <b>Ticket #{ticket.id} creado</b>\n\n"
        f"Gracias, {html.escape(user.first_name or '')}. "
        "Un gestor revisará tu incidencia y te contactará si es necesario."
    )
    if settings.public_url:
        text += f'\n\n🔗 <a href="{settings.public_url}/tickets/{ticket.id}">Ver en el panel</a>'
    await _edit_or_ignore(callback.message, text)

    # Avisar al chat de origen si fue un grupo distinto del privado
    origin_chat_id = data.get("origin_chat_id")
    if origin_chat_id and origin_chat_id != callback.message.chat.id:
        try:
            await bot.send_message(
                origin_chat_id,
                f"📬 Se ha creado el ticket <b>#{ticket.id}</b> a partir de un reporte iniciado en este chat. "
                "El seguimiento continúa por privado con quien lo reportó.",
            )
        except Exception:
            logger.warning("No se pudo notificar al chat de origen %s", origin_chat_id)


# ---------------------------------------------------------------------------
# Gestión de tickets por DM (admin / team_leader / zone_leader)
# ---------------------------------------------------------------------------

@router.message(Command("tickets", "pendientes", "listar"))
async def cmd_tickets(message: Message) -> None:
    if not await _private_only(message) or message.from_user is None:
        return
    async with SessionLocal() as session:
        if not await services.can_manage(session, message.from_user.id):
            await message.answer(NO_PERMISSION)
            return
        tickets = await services.list_tickets(session, open_only=True, limit=20)
        total = await services.count_tickets(session, open_only=True)
    if not tickets:
        await message.answer("🎉 No hay tickets abiertos en este momento.")
        return
    text, kb = _build_ticket_list(tickets, total)
    await message.answer(text, reply_markup=kb)


@router.message(Command("ticket", "ver"))
async def cmd_ticket(message: Message, command: CommandObject) -> None:
    if not await _private_only(message) or message.from_user is None:
        return
    args = (command.args or "").split()
    if not args:
        await message.answer("Uso: <code>/ticket &lt;id&gt;</code>")
        return
    ticket_id = _parse_positive_int(args[0])
    if ticket_id is None:
        await message.answer("El ID del ticket debe ser un número positivo.")
        return
    async with SessionLocal() as session:
        if not await services.can_manage(session, message.from_user.id):
            await message.answer(NO_PERMISSION)
            return
        ticket = await services.get_ticket(session, ticket_id)
    if ticket is None:
        await message.answer(f"⚠️ No existe el ticket #{ticket_id}.")
        return
    await message.answer(
        notify.ticket_detail_text(ticket),
        reply_markup=keyboards.ticket_manage_keyboard(ticket),
    )


@router.message(Command("estado"))
async def cmd_estado(message: Message, command: CommandObject, bot: Bot) -> None:
    if not await _private_only(message) or message.from_user is None:
        return
    args = (command.args or "").split()
    if len(args) < 2:
        await message.answer(
            "Uso: <code>/estado &lt;id&gt; &lt;abierto|en_curso|resuelto|cerrado&gt;</code>"
        )
        return
    ticket_id = _parse_positive_int(args[0])
    if ticket_id is None:
        await message.answer("El ID del ticket debe ser un número positivo.")
        return
    new_status = args[1].lower()
    user = message.from_user
    async with SessionLocal() as session:
        try:
            ticket = await services.update_status(
                session,
                ticket_id,
                new_status,
                actor_id=user.id,
                actor_name=user.full_name,
                enforce_permissions=True,
            )
        except services.PermissionDeniedError as exc:
            await message.answer(f"⛔ {exc}")
            return
        except (services.TicketNotFoundError, ValueError) as exc:
            await message.answer(f"⚠️ {exc}")
            return
    await notify.update_channel_message(bot, ticket)
    await message.answer(
        f"✅ Estado del ticket #{ticket.id}: <b>{html.escape(status_label(ticket.status))}</b>\n\n"
        + notify.ticket_detail_text(ticket),
        reply_markup=keyboards.ticket_manage_keyboard(ticket),
    )


@router.message(Command("prioridad"))
async def cmd_prioridad(message: Message, command: CommandObject, bot: Bot) -> None:
    if not await _private_only(message) or message.from_user is None:
        return
    args = (command.args or "").split()
    if len(args) < 2:
        await message.answer(
            "Uso: <code>/prioridad &lt;id&gt; &lt;baja|media|alta|critica&gt;</code>"
        )
        return
    ticket_id = _parse_positive_int(args[0])
    if ticket_id is None:
        await message.answer("El ID del ticket debe ser un número positivo.")
        return
    new_priority = args[1].lower()
    user = message.from_user
    async with SessionLocal() as session:
        try:
            ticket = await services.update_priority(
                session,
                ticket_id,
                new_priority,
                actor_id=user.id,
                actor_name=user.full_name,
                enforce_permissions=True,
            )
        except services.PermissionDeniedError as exc:
            await message.answer(f"⛔ {exc}")
            return
        except (services.TicketNotFoundError, ValueError) as exc:
            await message.answer(f"⚠️ {exc}")
            return
    await notify.update_channel_message(bot, ticket)
    await message.answer(
        f"✅ Prioridad del ticket #{ticket.id}: <b>{html.escape(priority_label(ticket.priority))}</b>\n\n"
        + notify.ticket_detail_text(ticket),
        reply_markup=keyboards.ticket_manage_keyboard(ticket),
    )


@router.message(Command("nota"))
async def cmd_nota(message: Message, command: CommandObject) -> None:
    if not await _private_only(message) or message.from_user is None:
        return
    raw = (command.args or "").strip()
    id_part, _, note_text = raw.partition(" ")
    ticket_id = _parse_positive_int(id_part) if id_part else None
    note_text = note_text.strip()
    if ticket_id is None or not note_text:
        await message.answer("Uso: <code>/nota &lt;id&gt; &lt;texto de la nota&gt;</code>")
        return
    user = message.from_user
    async with SessionLocal() as session:
        try:
            ticket = await services.add_note(
                session,
                ticket_id,
                note_text,
                actor_id=user.id,
                actor_name=user.full_name,
                enforce_permissions=True,
            )
        except services.PermissionDeniedError as exc:
            await message.answer(f"⛔ {exc}")
            return
        except (services.TicketNotFoundError, ValueError) as exc:
            await message.answer(f"⚠️ {exc}")
            return
    await message.answer(
        f"✅ Nota añadida al ticket #{ticket.id}.\n\n" + notify.ticket_detail_text(ticket),
        reply_markup=keyboards.ticket_manage_keyboard(ticket),
    )


@router.message(Command("asignarme"))
async def cmd_asignarme(message: Message, command: CommandObject, bot: Bot) -> None:
    if not await _private_only(message) or message.from_user is None:
        return
    args = (command.args or "").split()
    ticket_id = _parse_positive_int(args[0]) if args else None
    if ticket_id is None:
        await message.answer("Uso: <code>/asignarme &lt;id&gt;</code>")
        return
    user = message.from_user
    async with SessionLocal() as session:
        try:
            ticket = await services.assign_ticket(
                session,
                ticket_id,
                assignee_id=user.id,
                assignee_name=user.full_name,
                actor_id=user.id,
                actor_name=user.full_name,
                enforce_permissions=True,
            )
        except services.PermissionDeniedError as exc:
            await message.answer(f"⛔ {exc}")
            return
        except (services.TicketNotFoundError, ValueError) as exc:
            await message.answer(f"⚠️ {exc}")
            return
    await notify.update_channel_message(bot, ticket)
    await message.answer(
        f"✅ Ticket #{ticket.id} asignado a ti.\n\n" + notify.ticket_detail_text(ticket),
        reply_markup=keyboards.ticket_manage_keyboard(ticket),
    )


@router.message(Command("resolver", "cerrar"))
async def cmd_resolver_cerrar(message: Message, command: CommandObject, bot: Bot) -> None:
    if not await _private_only(message) or message.from_user is None:
        return
    command_name = (command.command or "").lower()
    new_status = "resuelto" if command_name == "resolver" else "cerrado"
    args = (command.args or "").split()
    ticket_id = _parse_positive_int(args[0]) if args else None
    if ticket_id is None:
        await message.answer(f"Uso: <code>/{command_name} &lt;id&gt;</code>")
        return
    user = message.from_user
    async with SessionLocal() as session:
        try:
            ticket = await services.update_status(
                session,
                ticket_id,
                new_status,
                actor_id=user.id,
                actor_name=user.full_name,
                enforce_permissions=True,
            )
        except services.PermissionDeniedError as exc:
            await message.answer(f"⛔ {exc}")
            return
        except (services.TicketNotFoundError, ValueError) as exc:
            await message.answer(f"⚠️ {exc}")
            return
    await notify.update_channel_message(bot, ticket)
    await message.answer(
        f"✅ Ticket #{ticket.id} marcado como <b>{html.escape(status_label(ticket.status))}</b>.\n\n"
        + notify.ticket_detail_text(ticket),
        reply_markup=keyboards.ticket_manage_keyboard(ticket),
    )


@router.message(Command("rol"))
async def cmd_role(message: Message, command: CommandObject) -> None:
    if not await _private_only(message) or message.from_user is None:
        return
    user = message.from_user
    async with SessionLocal() as session:
        if not await services.is_admin(session, user.id):
            await message.answer("⛔ Solo los administradores pueden asignar roles.")
            return
        args = (command.args or "").split()
        if len(args) < 2:
            await message.answer(
                "Uso: <code>/rol &lt;user_id&gt; &lt;admin|team_leader|zone_leader|user&gt; [@usuario]</code>"
            )
            return
        target_id = _parse_positive_int(args[0])
        if target_id is None:
            await message.answer("El ID de usuario debe ser un número positivo.")
            return
        role = args[1].lower()
        if role not in ROLE_VALUES:
            await message.answer(
                f"Rol no válido. Valores permitidos: <code>{', '.join(ROLE_VALUES)}</code>."
            )
            return
        username = args[2].lstrip("@") if len(args) > 2 else None
        try:
            await services.set_user_role(session, target_id, role, username=username)
        except ValueError as exc:
            await message.answer(f"⚠️ {exc}")
            return
    await message.answer(
        f"✅ Rol de <code>{target_id}</code> actualizado a <b>{html.escape(ROLE_LABELS[role])}</b>."
    )


# ---------------------------------------------------------------------------
# Callbacks inline de gestión (mgr:*)
# ---------------------------------------------------------------------------

@router.callback_query(F.data.startswith("mgr:"))
async def cb_admin(callback: CallbackQuery, state: FSMContext, bot: Bot) -> None:
    parts = (callback.data or "").split(":")
    user = callback.from_user
    actor_name = user.full_name if user else "Gestor"
    actor_id = user.id if user else 0

    async with SessionLocal() as session:
        if not await services.can_manage(session, actor_id):
            await callback.answer("⛔ No tienes permisos para gestionar tickets.", show_alert=True)
            return

        action = parts[1] if len(parts) > 1 else ""

        if action == "list":
            tickets = await services.list_tickets(session, open_only=True, limit=20)
            total = await services.count_tickets(session, open_only=True)
            if not tickets:
                if callback.message:
                    await _edit_or_ignore(callback.message, "🎉 No hay tickets abiertos en este momento.")
                await callback.answer()
                return
            text, kb = _build_ticket_list(tickets, total)
            if callback.message:
                await _edit_or_ignore(callback.message, text, kb)
            await callback.answer()
            return

        try:
            ticket_id = int(parts[2])
        except (IndexError, ValueError):
            await callback.answer("Botón no válido.", show_alert=True)
            return

        if action == "note":
            ticket = await services.get_ticket(session, ticket_id)
            if ticket is None:
                await callback.answer(f"⚠️ No existe el ticket #{ticket_id}.", show_alert=True)
                return
            await state.set_state(AdminForm.note)
            await state.set_data({"ticket_id": ticket_id})
            if callback.message:
                await callback.message.answer(
                    f"✏️ Escribe la <b>nota</b> para el ticket #{ticket_id}. "
                    "Envíala como mensaje de texto o usa /cancelar."
                )
            await callback.answer()
            return

        try:
            if action == "view":
                ticket = await services.get_ticket(session, ticket_id)
                if ticket is None:
                    raise services.TicketNotFoundError(f"No existe el ticket #{ticket_id}.")
                confirmation = ""
            elif action == "status":
                ticket = await services.update_status(
                    session,
                    ticket_id,
                    parts[3] if len(parts) > 3 else "",
                    actor_id=actor_id,
                    actor_name=actor_name,
                    enforce_permissions=True,
                )
                await notify.update_channel_message(bot, ticket)
                confirmation = f"Estado actualizado a {status_label(ticket.status)} ✅"
            elif action == "pri":
                ticket = await services.update_priority(
                    session,
                    ticket_id,
                    parts[3] if len(parts) > 3 else "",
                    actor_id=actor_id,
                    actor_name=actor_name,
                    enforce_permissions=True,
                )
                await notify.update_channel_message(bot, ticket)
                confirmation = f"Prioridad actualizada a {priority_label(ticket.priority)} ✅"
            elif action == "assign":
                ticket = await services.assign_ticket(
                    session,
                    ticket_id,
                    assignee_id=actor_id,
                    assignee_name=actor_name,
                    actor_id=actor_id,
                    actor_name=actor_name,
                    enforce_permissions=True,
                )
                await notify.update_channel_message(bot, ticket)
                confirmation = "Ticket asignado a ti ✅"
            else:
                await callback.answer("Acción no reconocida.", show_alert=True)
                return
        except services.PermissionDeniedError as exc:
            await callback.answer(f"⛔ {exc}", show_alert=True)
            return
        except (services.TicketNotFoundError, ValueError) as exc:
            await callback.answer(f"⚠️ {exc}", show_alert=True)
            return

    if callback.message:
        await _edit_or_ignore(
            callback.message,
            notify.ticket_detail_text(ticket),
            keyboards.ticket_manage_keyboard(ticket),
        )
    await callback.answer(confirmation)


# ---------------------------------------------------------------------------
# FSM de nota para gestores
# ---------------------------------------------------------------------------

@router.message(AdminForm.note, F.text)
async def msg_admin_note(message: Message, state: FSMContext) -> None:
    if message.from_user is None:
        return
    data = await state.get_data()
    ticket_id = data.get("ticket_id")
    if not ticket_id:
        await state.clear()
        await message.answer("No hay ningún ticket seleccionado. Usa /ticket &lt;id&gt;.")
        return
    note_text = (message.text or "").strip()
    if len(note_text) < 2:
        await message.answer("La nota es demasiado corta. Escribe el texto o usa /cancelar.")
        return
    user = message.from_user
    async with SessionLocal() as session:
        try:
            ticket = await services.add_note(
                session,
                int(ticket_id),
                note_text,
                actor_id=user.id,
                actor_name=user.full_name,
                enforce_permissions=True,
            )
        except services.PermissionDeniedError as exc:
            await state.clear()
            await message.answer(f"⛔ {exc}")
            return
        except (services.TicketNotFoundError, ValueError) as exc:
            await state.clear()
            await message.answer(f"⚠️ {exc}")
            return
    await state.clear()
    await message.answer(
        f"✅ Nota añadida al ticket #{ticket.id}.\n\n" + notify.ticket_detail_text(ticket),
        reply_markup=keyboards.ticket_manage_keyboard(ticket),
    )


@router.message(AdminForm.note)
async def msg_admin_note_invalid(message: Message) -> None:
    await message.answer("Envía la nota como mensaje de texto o usa /cancelar.")


# ---------------------------------------------------------------------------
# Fallbacks
# ---------------------------------------------------------------------------

@router.message(F.chat.type == "private")
async def fallback_private(message: Message, state: FSMContext) -> None:
    if await state.get_state() is not None:
        return
    await message.answer(
        "No he entendido ese mensaje. Usa /reportar para crear una incidencia o /ayuda para ver los comandos."
    )


@router.callback_query()
async def fallback_callback(callback: CallbackQuery) -> None:
    await callback.answer("Esta acción ya no está disponible.", show_alert=False)
