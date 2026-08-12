"""Shared helpers: money math (integer micro-USDT), time, safe Telegram sends.

All USDT amounts are stored as integers in *micro-USDT* (1 USDT = 1_000_000).
Both USDT on TRON (TRC-20) and USDT on TON use 6 decimals, so this maps 1:1
to on-chain units and completely avoids floating point errors.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from loguru import logger

MICRO: int = 1_000_000


def usdt_to_micro(value: str | float | Decimal) -> int:
    """Convert a human USDT amount ("9.99") to integer micro-USDT."""
    try:
        d = Decimal(str(value))
    except InvalidOperation as exc:  # pragma: no cover
        raise ValueError(f"invalid USDT amount: {value!r}") from exc
    if d <= 0:
        raise ValueError("amount must be positive")
    return int(d * MICRO)


def micro_to_usdt(micro: int) -> str:
    """Format micro-USDT as a human readable string, e.g. 10013000 -> '10.013'."""
    d = Decimal(micro) / MICRO
    s = format(d, "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s


def utcnow() -> datetime:
    """Naive UTC now — stored consistently in the DB."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def fmt_dt(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M UTC")


async def safe_send(bot: Bot, chat_id: int, text: str, **kwargs) -> bool:
    """Send a message, swallowing Telegram errors (user blocked bot etc.)."""
    try:
        await bot.send_message(chat_id, text, **kwargs)
        return True
    except TelegramAPIError as exc:
        logger.warning("could not message {}: {}", chat_id, exc)
        return False
