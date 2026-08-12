"""Seed script — creates 3 default plans if the plans table is empty.

Run:  python seed.py           (locally)
      docker compose run --rm bot python seed.py
"""

from __future__ import annotations

import asyncio

from loguru import logger
from sqlalchemy import func, select

from bot.db import SessionMaker, init_db
from bot.models import Plan
from bot.utils import usdt_to_micro

DEFAULT_PLANS = [
    ("1 Month", 30, "10"),
    ("3 Months", 90, "25"),
    ("12 Months", 365, "80"),
]


async def main() -> None:
    await init_db()
    async with SessionMaker() as session:
        count = await session.scalar(select(func.count()).select_from(Plan))
        if count:
            logger.info("plans table already has {} plans — nothing to do", count)
            return
        for name, days, price in DEFAULT_PLANS:
            session.add(
                Plan(
                    name=name,
                    duration_days=days,
                    price_usdt=usdt_to_micro(price),
                    is_active=True,
                )
            )
            logger.info("created plan: {} ({} days, {} USDT)", name, days, price)
        await session.commit()
        logger.info("done — 3 default plans created")


if __name__ == "__main__":
    asyncio.run(main())
