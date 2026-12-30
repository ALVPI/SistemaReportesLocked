"""Arranque del bot de Telegram (long polling)."""
from __future__ import annotations

import asyncio
import logging
import sys

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand

from app.bot.handlers import router
from app.config import settings
from app.db import init_db

logger = logging.getLogger(__name__)

BOT_COMMANDS = [
    BotCommand(command="reportar", description="Crear una incidencia"),
    BotCommand(command="tickets", description="Listar tickets abiertos (gestores)"),
    BotCommand(command="ticket", description="Ver detalle de un ticket (gestores)"),
    BotCommand(command="cancelar", description="Cancelar la operación actual"),
    BotCommand(command="ayuda", description="Mostrar la ayuda"),
]


def build_dispatcher() -> Dispatcher:
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)
    return dp


async def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    if not settings.bot_token:
        logger.error("BOT_TOKEN no está configurado. Define BOT_TOKEN en el entorno o en .env.")
        sys.exit(1)

    await init_db()

    if settings.channel_id is None:
        logger.warning(
            "INCIDENTS_CHANNEL_ID no está configurado: los tickets no se publicarán en ningún canal."
        )

    bot = Bot(
        token=settings.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = build_dispatcher()

    try:
        await bot.set_my_commands(BOT_COMMANDS)
    except Exception as exc:  # no crítico
        logger.warning("No se pudieron registrar los comandos del bot: %s", exc)

    try:
        await bot.delete_webhook(drop_pending_updates=True)
    except Exception as exc:
        logger.warning("No se pudo eliminar el webhook: %s", exc)

    logger.info("Bot iniciado en modo polling")
    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        await bot.session.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        pass
