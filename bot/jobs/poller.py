"""Payment poller — every POLL_INTERVAL_SECONDS reads incoming transfers from
TronGrid / TON Center and feeds them through the idempotent matcher.

The scheduler runs this job with max_instances=1, so two polls can never
overlap; the UNIQUE tx_hash constraint additionally guards against any race.
"""

from __future__ import annotations

import httpx
from aiogram import Bot
from loguru import logger

from bot.config import settings
from bot.db import SessionMaker
from bot.services.payments import Transfer, process_transfer
from bot.services.ton import fetch_ton_transfers
from bot.services.tron import fetch_tron_transfers


async def poll_payments(bot: Bot) -> None:
    transfers: list[Transfer] = []
    async with httpx.AsyncClient(timeout=20) as client:
        if settings.tron_address:
            try:
                transfers += await fetch_tron_transfers(client)
            except Exception as exc:  # noqa: BLE001 - network errors must not kill the job
                logger.error("TRON poll failed: {}", exc)
        if settings.ton_address:
            try:
                transfers += await fetch_ton_transfers(client)
            except Exception as exc:  # noqa: BLE001
                logger.error("TON poll failed: {}", exc)

    if not transfers:
        return

    async with SessionMaker() as session:
        for transfer in transfers:
            try:
                await process_transfer(session, bot, transfer)
            except Exception:  # noqa: BLE001 - one bad tx must not block the rest
                logger.exception("failed to process transfer {}", transfer.tx_hash)
                await session.rollback()
