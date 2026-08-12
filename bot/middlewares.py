"""Dispatcher middlewares: DB session per update, user upsert + language."""

from __future__ import annotations

from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject, User as TgUser
from sqlalchemy.ext.asyncio import async_sessionmaker

from bot.config import settings
from bot.models import User
from bot.utils import utcnow


class DbSessionMiddleware(BaseMiddleware):
    """Opens an AsyncSession per update and injects it as `session`."""

    def __init__(self, session_pool: async_sessionmaker) -> None:
        self.session_pool = session_pool

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        async with self.session_pool() as session:
            data["session"] = session
            return await handler(event, data)


class UserMiddleware(BaseMiddleware):
    """Upserts the Telegram user and injects `user` (DB row) and `lang`."""

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        tg_user: TgUser | None = data.get("event_from_user")
        session = data["session"]

        if tg_user is not None and not tg_user.is_bot:
            user = await session.get(User, tg_user.id)
            if user is None:
                user = User(
                    tg_id=tg_user.id,
                    username=tg_user.username,
                    language=settings.default_language,
                    created_at=utcnow(),
                )
                session.add(user)
                await session.commit()
            elif user.username != tg_user.username:
                user.username = tg_user.username
                await session.commit()
            data["user"] = user
            data["lang"] = user.language
        else:
            data["user"] = None
            data["lang"] = settings.default_language

        return await handler(event, data)
