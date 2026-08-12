"""Global error handler: log details, show a friendly message to the user."""

from __future__ import annotations

from aiogram import Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import ErrorEvent

from loguru import logger

from bot.config import settings
from bot.i18n import t

router = Router(name="errors")


@router.errors()
async def on_error(event: ErrorEvent) -> bool:
    logger.opt(exception=event.exception).error(
        "unhandled error while processing update {}",
        event.update.update_id if event.update else "?",
    )
    try:
        update = event.update
        if update and update.callback_query:
            await update.callback_query.answer(
                t("error_generic", settings.default_language), show_alert=True
            )
        elif update and update.message:
            await update.message.answer(t("error_generic", settings.default_language))
    except TelegramAPIError:
        pass
    return True
