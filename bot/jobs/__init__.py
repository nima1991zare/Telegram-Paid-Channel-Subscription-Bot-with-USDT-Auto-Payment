"""APScheduler setup for all background jobs."""

from __future__ import annotations

from aiogram import Bot
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from bot.config import settings
from bot.jobs.expiry import check_subscriptions, expire_invoices
from bot.jobs.poller import poll_payments


def setup_scheduler(bot: Bot) -> AsyncIOScheduler:
    scheduler = AsyncIOScheduler(timezone="UTC")
    scheduler.add_job(
        poll_payments,
        "interval",
        seconds=settings.poll_interval_seconds,
        args=[bot],
        max_instances=1,
        coalesce=True,
        id="poll_payments",
    )
    scheduler.add_job(
        expire_invoices,
        "interval",
        minutes=1,
        args=[bot],
        max_instances=1,
        coalesce=True,
        id="expire_invoices",
    )
    scheduler.add_job(
        check_subscriptions,
        "interval",
        minutes=5,
        args=[bot],
        max_instances=1,
        coalesce=True,
        id="check_subscriptions",
    )
    return scheduler
