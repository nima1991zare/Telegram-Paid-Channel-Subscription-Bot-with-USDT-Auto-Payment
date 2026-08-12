"""Expiry jobs: close stale invoices, kick expired members, send reminders."""

from __future__ import annotations

from datetime import timedelta

from aiogram import Bot
from loguru import logger
from sqlalchemy import select

from bot.config import settings
from bot.db import SessionMaker
from bot.i18n import t
from bot.keyboards.user import renew_kb
from bot.models import Invoice, InvoiceStatus, Subscription, User
from bot.services.subscriptions import kick_from_channel
from bot.utils import fmt_dt, safe_send, utcnow


async def expire_invoices(bot: Bot) -> None:
    """Mark overdue invoices as expired and notify their owners.

    PENDING invoices expire after INVOICE_TTL_MINUTES.
    PARTIAL invoices stay open for EXPIRED_GRACE_HOURS to allow top-ups.
    Late payments to expired invoices are still credited by the matcher.
    """
    now = utcnow()
    async with SessionMaker() as session:
        rows = (
            await session.execute(
                select(Invoice, User)
                .join(User, Invoice.user_id == User.tg_id)
                .where(Invoice.status == InvoiceStatus.PENDING, Invoice.expires_at <= now)
            )
        ).all()
        for invoice, user in rows:
            invoice.status = InvoiceStatus.EXPIRED
            logger.info("invoice #{} expired (pending)", invoice.id)
            await safe_send(bot, user.tg_id, t("invoice_expired", user.language, id=invoice.id))

        partial_cutoff = now - timedelta(hours=settings.expired_grace_hours)
        rows = (
            await session.execute(
                select(Invoice, User)
                .join(User, Invoice.user_id == User.tg_id)
                .where(
                    Invoice.status == InvoiceStatus.PARTIAL,
                    Invoice.created_at <= partial_cutoff,
                )
            )
        ).all()
        for invoice, user in rows:
            invoice.status = InvoiceStatus.EXPIRED
            logger.info("invoice #{} expired (partial, grace elapsed)", invoice.id)
            await safe_send(bot, user.tg_id, t("partial_expired", user.language, id=invoice.id))

        await session.commit()


async def check_subscriptions(bot: Bot) -> None:
    """Kick expired members and send 3-day / 1-day renewal reminders."""
    now = utcnow()
    async with SessionMaker() as session:
        # --- expired: kick + notify ---
        rows = (
            await session.execute(
                select(Subscription, User)
                .join(User, Subscription.user_id == User.tg_id)
                .where(Subscription.is_active.is_(True), Subscription.expires_at <= now)
            )
        ).all()
        for sub, user in rows:
            sub.is_active = False
            await kick_from_channel(bot, user.tg_id)
            await safe_send(
                bot,
                user.tg_id,
                t("kicked_expired", user.language),
                reply_markup=renew_kb(user.language),
            )
            logger.info("subscription of {} expired", user.tg_id)

        # --- reminders: 1 day first (also silences the 3-day one), then 3 days ---
        for days, flag in ((1, "reminder_1d_sent"), (3, "reminder_3d_sent")):
            rows = (
                await session.execute(
                    select(Subscription, User)
                    .join(User, Subscription.user_id == User.tg_id)
                    .where(
                        Subscription.is_active.is_(True),
                        Subscription.expires_at > now,
                        Subscription.expires_at <= now + timedelta(days=days),
                        getattr(Subscription, flag).is_(False),
                    )
                )
            ).all()
            for sub, user in rows:
                setattr(sub, flag, True)
                if days == 1:
                    sub.reminder_3d_sent = True  # don't send a 3d reminder afterwards
                await safe_send(
                    bot,
                    user.tg_id,
                    t("sub_reminder", user.language, days=days, expires=fmt_dt(sub.expires_at)),
                    reply_markup=renew_kb(user.language),
                )
                logger.info("sent {}d reminder to {}", days, user.tg_id)

        await session.commit()
