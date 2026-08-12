"""subgate — Telegram paid-channel subscription bot with USDT auto-payments.

Entry point: wires up logging, DB, dispatcher, middlewares, routers and jobs.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand
from loguru import logger

from bot.config import settings
from bot.db import SessionMaker, init_db
from bot.handlers import admin, errors, user
from bot.jobs import setup_scheduler
from bot.middlewares import DbSessionMiddleware, UserMiddleware


def setup_logging() -> None:
    logger.remove()
    logger.add(sys.stderr, level="INFO")
    Path("data").mkdir(exist_ok=True)
    logger.add(
        "data/bot.log",
        level="INFO",
        rotation="10 MB",
        retention=5,
        encoding="utf-8",
        enqueue=True,
    )


async def set_commands(bot: Bot) -> None:
    await bot.set_my_commands(
        [
            BotCommand(command="start", description="Start / main menu"),
            BotCommand(command="plans", description="View subscription plans"),
            BotCommand(command="status", description="My subscription status"),
            BotCommand(command="language", description="Change language / تغییر زبان"),
        ]
    )


async def main() -> None:
    setup_logging()
    logger.info("starting subgate…")

    await init_db()

    bot = Bot(
        token=settings.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher(storage=MemoryStorage())

    # Middlewares (order matters: session first, then user upsert).
    dp.update.middleware(DbSessionMiddleware(SessionMaker))
    dp.update.middleware(UserMiddleware())

    # Routers (admin first so its filters take priority, errors last).
    dp.include_router(admin.router)
    dp.include_router(user.router)
    dp.include_router(errors.router)

    scheduler = setup_scheduler(bot)
    scheduler.start()

    await set_commands(bot)
    await bot.delete_webhook(drop_pending_updates=True)

    logger.info("polling started (admins: {})", settings.admin_id_list)
    try:
        await dp.start_polling(bot)
    finally:
        scheduler.shutdown(wait=False)
        await bot.session.close()
        logger.info("bye")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        pass
