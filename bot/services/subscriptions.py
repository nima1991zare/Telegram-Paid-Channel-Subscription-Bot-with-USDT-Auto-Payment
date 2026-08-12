"""Subscription lifecycle: extend/reduce, invite links, channel kicks."""

from __future__ import annotations

import time
from datetime import datetime, timedelta

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from loguru import logger
from sqlalchemy.ext.asyncio import AsyncSession

from bot.config import settings
from bot.models import Subscription
from bot.utils import utcnow


async def get_subscription(session: AsyncSession, tg_id: int) -> Subscription | None:
    return await session.get(Subscription, tg_id)


async def extend_subscription(session: AsyncSession, tg_id: int, days: int) -> datetime:
    """Activate or extend a subscription. Does NOT commit — caller commits."""
    now = utcnow()
    sub = await session.get(Subscription, tg_id)
    if sub is None:
        sub = Subscription(user_id=tg_id, expires_at=now + timedelta(days=days), is_active=True)
        session.add(sub)
    else:
        base = sub.expires_at if (sub.is_active and sub.expires_at > now) else now
        sub.expires_at = base + timedelta(days=days)
        sub.is_active = True
        sub.reminder_3d_sent = False
        sub.reminder_1d_sent = False
    return sub.expires_at


async def reduce_subscription(
    session: AsyncSession, tg_id: int, days: int
) -> tuple[datetime, bool] | None:
    """Subtract days. Returns (new_expiry, still_active) or None if no sub."""
    sub = await session.get(Subscription, tg_id)
    if sub is None:
        return None
    sub.expires_at -= timedelta(days=days)
    if sub.expires_at <= utcnow():
        sub.is_active = False
    return sub.expires_at, sub.is_active


async def create_invite_link(bot: Bot) -> str:
    """Single-use invite link: member_limit=1, expires in 1 hour."""
    link = await bot.create_chat_invite_link(
        chat_id=settings.channel_id,
        member_limit=1,
        expire_date=int(time.time()) + 3600,
    )
    return link.invite_link


async def kick_from_channel(bot: Bot, tg_id: int) -> bool:
    """Kick (ban + immediate unban) so the user can rejoin after renewing."""
    try:
        await bot.ban_chat_member(settings.channel_id, tg_id)
        await bot.unban_chat_member(settings.channel_id, tg_id, only_if_banned=True)
        logger.info("kicked {} from channel", tg_id)
        return True
    except TelegramAPIError as exc:
        logger.warning("could not kick {} from channel: {}", tg_id, exc)
        return False
