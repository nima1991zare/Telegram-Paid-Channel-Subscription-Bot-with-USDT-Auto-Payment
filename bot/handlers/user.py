"""User-facing handlers: start, plans, buy flow, status, language."""

from __future__ import annotations

import html
from math import ceil

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.types import BufferedInputFile, CallbackQuery, Message
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from bot.config import settings
from bot.i18n import t
from bot.keyboards.user import (
    InvoiceCb,
    LangCb,
    MenuCb,
    NetCb,
    PlanCb,
    invoice_kb,
    language_kb,
    main_menu_kb,
    networks_kb,
    plans_kb,
    status_kb,
)
from bot.models import Invoice, InvoiceStatus, Network, Plan, User
from bot.services.payments import TooManyOpenInvoices, create_invoice, invoice_ref
from bot.services.qr import make_qr_png
from bot.services.subscriptions import create_invite_link, get_subscription
from bot.utils import fmt_dt, micro_to_usdt, utcnow

router = Router(name="user")


async def _active_plans(session: AsyncSession) -> list[Plan]:
    rows = await session.scalars(
        select(Plan).where(Plan.is_active.is_(True)).order_by(Plan.duration_days)
    )
    return list(rows.all())


# ---------------------------------------------------------------- start / menu


@router.message(CommandStart())
async def cmd_start(message: Message, lang: str) -> None:
    name = html.escape(message.from_user.first_name or "friend")
    await message.answer(
        t("start_welcome", lang, name=name), reply_markup=main_menu_kb(lang)
    )


@router.callback_query(MenuCb.filter(F.action == "home"))
async def cb_home(callback: CallbackQuery, lang: str) -> None:
    name = html.escape(callback.from_user.first_name or "friend")
    await callback.message.edit_text(
        t("start_welcome", lang, name=name), reply_markup=main_menu_kb(lang)
    )
    await callback.answer()


# ----------------------------------------------------------------------- plans


async def _render_plans(session: AsyncSession, lang: str) -> tuple[str, object]:
    plans = await _active_plans(session)
    if not plans:
        return t("no_plans", lang), main_menu_kb(lang)
    return t("plans_title", lang), plans_kb(plans, lang)


@router.message(Command("plans"))
async def cmd_plans(message: Message, session: AsyncSession, lang: str) -> None:
    text, kb = await _render_plans(session, lang)
    await message.answer(text, reply_markup=kb)


@router.callback_query(MenuCb.filter(F.action == "plans"))
async def cb_plans(callback: CallbackQuery, session: AsyncSession, lang: str) -> None:
    text, kb = await _render_plans(session, lang)
    try:
        await callback.message.edit_text(text, reply_markup=kb)
    except TelegramBadRequest:
        await callback.message.answer(text, reply_markup=kb)
    await callback.answer()


@router.callback_query(PlanCb.filter())
async def cb_pick_plan(
    callback: CallbackQuery, callback_data: PlanCb, session: AsyncSession, lang: str
) -> None:
    plan = await session.get(Plan, callback_data.plan_id)
    if plan is None or not plan.is_active:
        await callback.answer(t("no_plans", lang), show_alert=True)
        return
    if not settings.tron_address and not settings.ton_address:
        await callback.answer(t("no_networks", lang), show_alert=True)
        return
    await callback.message.edit_text(
        t("choose_network", lang, plan=html.escape(plan.name), price=micro_to_usdt(plan.price_usdt)),
        reply_markup=networks_kb(plan.id, lang),
    )
    await callback.answer()


# --------------------------------------------------------------------- invoice


@router.callback_query(NetCb.filter())
async def cb_pick_network(
    callback: CallbackQuery,
    callback_data: NetCb,
    session: AsyncSession,
    user: User,
    lang: str,
) -> None:
    plan = await session.get(Plan, callback_data.plan_id)
    if plan is None or not plan.is_active:
        await callback.answer(t("no_plans", lang), show_alert=True)
        return
    network = Network(callback_data.network)

    try:
        invoice = await create_invoice(session, user, plan, network)
    except TooManyOpenInvoices:
        await callback.answer(
            t("too_many_invoices", lang, max=settings.max_open_invoices), show_alert=True
        )
        return

    comment_line = (
        t("invoice_comment_line", lang, comment=invoice_ref(invoice.id))
        if network == Network.TON
        else ""
    )
    caption = t(
        "invoice_caption",
        lang,
        id=invoice.id,
        plan=html.escape(plan.name),
        network="TRON (TRC-20)" if network == Network.TRC20 else "TON",
        amount=micro_to_usdt(invoice.unique_amount),
        address=invoice.address,
        comment_line=comment_line,
        minutes=settings.invoice_ttl_minutes,
    )
    qr = make_qr_png(invoice.address)
    await callback.message.answer_photo(
        BufferedInputFile(qr, filename=f"invoice_{invoice.id}.png"),
        caption=caption,
        reply_markup=invoice_kb(invoice.id, lang),
    )
    await callback.answer()


@router.callback_query(InvoiceCb.filter(F.action == "cancel"))
async def cb_cancel_invoice(
    callback: CallbackQuery,
    callback_data: InvoiceCb,
    session: AsyncSession,
    user: User,
    lang: str,
) -> None:
    invoice = await session.get(Invoice, callback_data.invoice_id)
    if invoice is None or invoice.user_id != user.tg_id:
        await callback.answer(t("invoice_not_open", lang), show_alert=True)
        return
    if invoice.status != InvoiceStatus.PENDING:
        await callback.answer(t("invoice_not_open", lang), show_alert=True)
        return
    invoice.status = InvoiceStatus.EXPIRED
    await session.commit()
    try:
        await callback.message.edit_caption(
            caption=t("invoice_cancelled", lang, id=invoice.id), reply_markup=None
        )
    except TelegramBadRequest:
        await callback.message.answer(t("invoice_cancelled", lang, id=invoice.id))
    await callback.answer()


# ---------------------------------------------------------------------- status


async def _render_status(
    session: AsyncSession, user: User, lang: str
) -> tuple[str, object]:
    sub = await get_subscription(session, user.tg_id)
    now = utcnow()
    if sub is None:
        return t("status_none", lang), status_kb(lang, active=False)
    if sub.is_active and sub.expires_at > now:
        days_left = max(0, ceil((sub.expires_at - now).total_seconds() / 86400))
        return (
            t("status_active", lang, expires=fmt_dt(sub.expires_at), days_left=days_left),
            status_kb(lang, active=True),
        )
    return (
        t("status_inactive", lang, expires=fmt_dt(sub.expires_at)),
        status_kb(lang, active=False),
    )


@router.message(Command("status"))
async def cmd_status(message: Message, session: AsyncSession, user: User, lang: str) -> None:
    text, kb = await _render_status(session, user, lang)
    await message.answer(text, reply_markup=kb)


@router.callback_query(MenuCb.filter(F.action == "status"))
async def cb_status(
    callback: CallbackQuery, session: AsyncSession, user: User, lang: str
) -> None:
    text, kb = await _render_status(session, user, lang)
    try:
        await callback.message.edit_text(text, reply_markup=kb)
    except TelegramBadRequest:
        await callback.message.answer(text, reply_markup=kb)
    await callback.answer()


@router.callback_query(MenuCb.filter(F.action == "invite"))
async def cb_get_invite(
    callback: CallbackQuery, session: AsyncSession, user: User, lang: str
) -> None:
    sub = await get_subscription(session, user.tg_id)
    if sub is None or not sub.is_active or sub.expires_at <= utcnow():
        await callback.answer(t("no_active_sub", lang), show_alert=True)
        return
    link = await create_invite_link(callback.bot)
    await callback.message.answer(
        t("invite_fresh", lang, link=link), disable_web_page_preview=True
    )
    await callback.answer()


# -------------------------------------------------------------------- language


@router.message(Command("language"))
async def cmd_language(message: Message, lang: str) -> None:
    await message.answer(t("language_title", lang), reply_markup=language_kb())


@router.callback_query(MenuCb.filter(F.action == "language"))
async def cb_language(callback: CallbackQuery, lang: str) -> None:
    await callback.message.edit_text(t("language_title", lang), reply_markup=language_kb())
    await callback.answer()


@router.callback_query(LangCb.filter())
async def cb_set_language(
    callback: CallbackQuery, callback_data: LangCb, session: AsyncSession, user: User
) -> None:
    user.language = callback_data.code
    await session.commit()
    lang = callback_data.code
    name = html.escape(callback.from_user.first_name or "friend")
    await callback.answer(t("language_set", lang))
    try:
        await callback.message.edit_text(
            t("start_welcome", lang, name=name), reply_markup=main_menu_kb(lang)
        )
    except TelegramBadRequest:
        pass
