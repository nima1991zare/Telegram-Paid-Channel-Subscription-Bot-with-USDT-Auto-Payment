"""Invoice creation and on-chain transfer matching.

Matching strategy (see README "How payment matching works"):

1. **Idempotency** — every observed transfer is recorded in `payments` with a
   UNIQUE tx_hash. A transfer already recorded is skipped, which makes the
   poller safe against restarts, overlaps and race conditions.
2. **Comment match (TON only)** — if the transfer comment contains "INV-<id>"
   it is attributed to that invoice directly.
3. **Unique-amount match** — every open invoice gets a unique fractional part
   (3 random decimals, e.g. 10 USDT -> 10.013). An incoming transfer whose
   fractional part equals an open invoice's fractional part belongs to that
   invoice. This also covers under-/overpayment for that invoice.
4. **Same-sender top-up** — a transfer from the wallet that already partially
   paid an invoice is credited to that invoice.
5. **Late payment grace** — a transfer exactly matching a recently expired
   invoice (within EXPIRED_GRACE_HOURS) is still credited.
6. Anything else is recorded as unmatched and admins are notified.
"""

from __future__ import annotations

import json
import random
import re
from dataclasses import dataclass
from datetime import timedelta

from aiogram import Bot
from loguru import logger
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from bot.config import settings
from bot.i18n import t
from bot.models import Invoice, InvoiceStatus, Network, Payment, Plan, User
from bot.services.subscriptions import create_invite_link, extend_subscription
from bot.utils import MICRO, fmt_dt, micro_to_usdt, safe_send, utcnow

INVOICE_REF_RE = re.compile(r"INV-(\d+)")

OPEN_STATUSES = (InvoiceStatus.PENDING, InvoiceStatus.PARTIAL)


class TooManyOpenInvoices(Exception):
    """User exceeded the open-invoice rate limit."""


@dataclass(slots=True)
class Transfer:
    """A normalized incoming on-chain USDT transfer."""

    network: Network
    tx_hash: str
    from_address: str
    amount: int  # micro-USDT
    comment: str | None = None


def invoice_ref(invoice_id: int) -> str:
    return f"INV-{invoice_id}"


def address_for(network: Network) -> str:
    return settings.tron_address if network == Network.TRC20 else settings.ton_address


async def create_invoice(
    session: AsyncSession, user: User, plan: Plan, network: Network
) -> Invoice:
    """Create an invoice with a unique payment amount for this network."""
    open_count = await session.scalar(
        select(func.count())
        .select_from(Invoice)
        .where(Invoice.user_id == user.tg_id, Invoice.status.in_(OPEN_STATUSES))
    )
    if (open_count or 0) >= settings.max_open_invoices:
        raise TooManyOpenInvoices

    # Fractional parts already used by open invoices on this network.
    taken_rows = await session.scalars(
        select(Invoice.unique_amount % MICRO).where(
            Invoice.network == network, Invoice.status.in_(OPEN_STATUSES)
        )
    )
    taken = set(taken_rows.all())

    base = plan.price_usdt
    unique_amount: int | None = None
    for _ in range(2000):
        suffix = random.randint(1, 999) * 1000  # 0.001 .. 0.999 USDT
        candidate = base + suffix
        frac = candidate % MICRO
        if frac != 0 and frac not in taken:
            unique_amount = candidate
            break
    if unique_amount is None:  # pragma: no cover - would need 999 open invoices
        raise RuntimeError("could not allocate a unique invoice amount")

    now = utcnow()
    invoice = Invoice(
        user_id=user.tg_id,
        plan_id=plan.id,
        amount_expected=base,
        unique_amount=unique_amount,
        network=network,
        address=address_for(network),
        status=InvoiceStatus.PENDING,
        created_at=now,
        expires_at=now + timedelta(minutes=settings.invoice_ttl_minutes),
    )
    session.add(invoice)
    await session.commit()
    await session.refresh(invoice)
    logger.info(
        "invoice #{} created: user={} plan={} network={} amount={}",
        invoice.id,
        user.tg_id,
        plan.id,
        network.value,
        micro_to_usdt(unique_amount),
    )
    return invoice


async def _find_invoice(session: AsyncSession, tr: Transfer) -> Invoice | None:
    now = utcnow()
    grace_cutoff = now - timedelta(hours=settings.expired_grace_hours)

    # 2. Comment match (TON)
    if tr.comment:
        m = INVOICE_REF_RE.search(tr.comment)
        if m:
            candidate = await session.get(Invoice, int(m.group(1)))
            if (
                candidate is not None
                and candidate.network == tr.network
                and (
                    candidate.status in OPEN_STATUSES
                    or (
                        candidate.status == InvoiceStatus.EXPIRED
                        and candidate.created_at >= grace_cutoff
                    )
                )
            ):
                return candidate

    # 3. Unique fractional-amount match among pending invoices.
    invoice = await session.scalar(
        select(Invoice)
        .where(
            Invoice.network == tr.network,
            Invoice.status == InvoiceStatus.PENDING,
            Invoice.unique_amount % MICRO == tr.amount % MICRO,
        )
        .order_by(Invoice.created_at.desc())
        .limit(1)
    )
    if invoice is not None:
        return invoice

    # 4. Top-up from the same wallet for a partially paid invoice.
    invoice = await session.scalar(
        select(Invoice)
        .where(
            Invoice.network == tr.network,
            Invoice.status == InvoiceStatus.PARTIAL,
            Invoice.from_address == tr.from_address,
        )
        .order_by(Invoice.created_at.desc())
        .limit(1)
    )
    if invoice is not None:
        return invoice

    # 5. Exact amount for a recently expired invoice (late payment).
    return await session.scalar(
        select(Invoice)
        .where(
            Invoice.network == tr.network,
            Invoice.status == InvoiceStatus.EXPIRED,
            Invoice.created_at >= grace_cutoff,
            Invoice.unique_amount == tr.amount,
        )
        .order_by(Invoice.created_at.desc())
        .limit(1)
    )


async def _notify_admins_unmatched(bot: Bot, tr: Transfer) -> None:
    for admin_id in settings.admin_id_list:
        await safe_send(
            bot,
            admin_id,
            t(
                "adm_unmatched_tx",
                settings.default_language,
                network=tr.network.value,
                amount=micro_to_usdt(tr.amount),
                from_addr=tr.from_address,
                tx=tr.tx_hash,
            ),
        )


async def process_transfer(session: AsyncSession, bot: Bot, tr: Transfer) -> None:
    """Idempotently credit a single incoming transfer. Commits on success."""
    # 1. Idempotency: skip anything we've already recorded.
    seen = await session.scalar(select(Payment.id).where(Payment.tx_hash == tr.tx_hash))
    if seen is not None:
        return

    invoice = await _find_invoice(session, tr)

    payment = Payment(
        invoice_id=invoice.id if invoice else None,
        tx_hash=tr.tx_hash,
        amount=tr.amount,
        network=tr.network,
        from_address=tr.from_address,
        created_at=utcnow(),
    )
    session.add(payment)
    try:
        await session.flush()
    except IntegrityError:
        # Another worker recorded this tx concurrently — safe to ignore.
        await session.rollback()
        logger.debug("duplicate tx skipped: {}", tr.tx_hash)
        return

    if invoice is None:
        await session.commit()
        logger.warning(
            "unmatched transfer: {} {} USDT from {} (tx {})",
            tr.network.value,
            micro_to_usdt(tr.amount),
            tr.from_address,
            tr.tx_hash,
        )
        await _notify_admins_unmatched(bot, tr)
        return

    invoice.amount_received += tr.amount
    if not invoice.from_address:
        invoice.from_address = tr.from_address

    user = await session.get(User, invoice.user_id)
    lang = user.language if user else settings.default_language

    if invoice.amount_received >= invoice.unique_amount:
        # Fully paid (overpayment accepted).
        invoice.status = InvoiceStatus.PAID
        invoice.paid_at = utcnow()
        invoice.tx_hash = tr.tx_hash
        plan = await session.get(Plan, invoice.plan_id)
        expires = await extend_subscription(session, invoice.user_id, plan.duration_days)
        await session.commit()
        logger.info(
            "invoice #{} PAID ({} USDT, tx {}), subscription until {}",
            invoice.id,
            micro_to_usdt(invoice.amount_received),
            tr.tx_hash,
            expires,
        )
        try:
            link = await create_invite_link(bot)
        except Exception as exc:  # noqa: BLE001 - notify anyway, log details
            logger.error("failed to create invite link for invoice #{}: {}", invoice.id, exc)
            link = None
        if link:
            await safe_send(
                bot,
                invoice.user_id,
                t("payment_success", lang, expires=fmt_dt(expires), link=link),
                disable_web_page_preview=True,
            )
        else:
            await safe_send(bot, invoice.user_id, t("payment_success_nolink", lang, expires=fmt_dt(expires)))
            await _notify_admins_invite_failure(bot, invoice.user_id)
    else:
        # Underpayment: keep the invoice open and ask for a top-up.
        invoice.status = InvoiceStatus.PARTIAL
        remaining = invoice.unique_amount - invoice.amount_received
        await session.commit()
        logger.info(
            "invoice #{} PARTIAL: received {} of {}",
            invoice.id,
            micro_to_usdt(invoice.amount_received),
            micro_to_usdt(invoice.unique_amount),
        )
        await safe_send(
            bot,
            invoice.user_id,
            t(
                "payment_partial",
                lang,
                received=micro_to_usdt(invoice.amount_received),
                remaining=micro_to_usdt(remaining),
                id=invoice.id,
            ),
        )


async def _notify_admins_invite_failure(bot: Bot, user_id: int) -> None:
    for admin_id in settings.admin_id_list:
        await safe_send(
            bot,
            admin_id,
            t("adm_invite_failed", settings.default_language, tg_id=user_id),
        )


def dump_json(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False, default=str)
