"""Audit trail for all admin actions."""

from __future__ import annotations

import json

from loguru import logger
from sqlalchemy.ext.asyncio import AsyncSession

from bot.models import AuditLog
from bot.utils import utcnow


async def log_action(
    session: AsyncSession, admin_id: int, action: str, payload: dict | None = None
) -> None:
    """Record an admin action. Does NOT commit — caller commits."""
    session.add(
        AuditLog(
            admin_id=admin_id,
            action=action,
            payload=json.dumps(payload, ensure_ascii=False, default=str) if payload else None,
            timestamp=utcnow(),
        )
    )
    logger.info("audit: admin={} action={} payload={}", admin_id, action, payload)
