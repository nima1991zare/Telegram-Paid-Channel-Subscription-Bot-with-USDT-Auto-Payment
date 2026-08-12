"""Admin panel: stats, plan management, member management, broadcast, export.

Access is restricted to Telegram IDs listed in ADMIN_IDS (.env).
Every mutating action is written to the audit_log table.
"""

from __future__ import annotations

import asyncio
import csv
import html
import io
from datetime import timedelta

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramRetryAfter
from aiogram.filters import BaseFilter, Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import BufferedInputFile, CallbackQuery, Message
from loguru import logger
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from bot.config import settings
from bot.i18n import t
from bot.keyboards.admin import (
    AdminCb,
    back_kb,
    broadcast_confirm_kb,
    export_kb,
    member_view_kb,
    members_kb,
    panel_kb,
    plan_view_kb,
    plans_admin_kb,
)
from bot.models import Invoice, InvoiceStatus, Payment, Plan, Subscription, User
from bot.services.audit import log_action
from bot.services.subscriptions import (
    create_invite_link,
    extend_subscription,
    kick_from_channel,
    reduce_subscription,
)
from bot.utils import fmt_dt, micro_to_usdt, safe_send, usdt_to_micro, utcnow


class AdminFilter(BaseFilter):
    async def __call__(self, event: Message | CallbackQuery) -> bool:
        return event.from_user is not None and event.from_user.id in settings.admin_id_list


router = Router(name="admin")
router.message.filter(AdminFilter())
router.callback_query.filter(AdminFilter())


# ------------------------------------------------------------------ FSM states


class PlanCreate(StatesGroup):
    name = State()
    days = State()
    price = State()


class PlanEdit(StatesGroup):
    value = State()  # data: plan_id, field


class MemberSearch(StatesGroup):
    query = State()


class DaysInput(StatesGroup):
    days = State()  # data: target, mode ("grant"|"revoke")


class Broadcast(StatesGroup):
    content = State()
    confirm = State()


async def _edit_or_answer(callback: CallbackQuery, text: str, kb) -> None:
    try:
        await callback.message.edit_text(text, reply_markup=kb)
    except TelegramBadRequest:
        await callback.message.answer(text, reply_markup=kb)


# ----------------------------------------------------------------------- panel


@router.message(Command("admin"))
async def cmd_admin(message: Message, state: FSMContext, lang: str) -> None:
    await state.clear()
    await message.answer(t("adm_panel", lang), reply_markup=panel_kb(lang))


@router.callback_query(AdminCb.filter(F.action == "panel"))
async def cb_panel(callback: CallbackQuery, state: FSMContext, lang: str) -> None:
    await state.clear()
    await _edit_or_answer(callback, t("adm_panel", lang), panel_kb(lang))
    await callback.answer()


@router.message(Command("cancel"))
async def cmd_cancel(message: Message, state: FSMContext, lang: str) -> None:
    await state.clear()
    await message.answer(t("adm_cancelled", lang), reply_markup=panel_kb(lang))


# ----------------------------------------------------------------------- stats


@router.callback_query(AdminCb.filter(F.action == "stats"))
async def cb_stats(callback: CallbackQuery, session: AsyncSession, lang: str) -> None:
    now = utcnow()

    active_subs = await session.scalar(
        select(func.count())
        .select_from(Subscription)
        .where(Subscription.is_active.is_(True), Subscription.expires_at > now)
    )
    pending = await session.scalar(
        select(func.count())
        .select_from(Invoice)
        .where(Invoice.status.in_((InvoiceStatus.PENDING, InvoiceStatus.PARTIAL)))
    )

    async def revenue(since=None) -> str:
        stmt = select(func.coalesce(func.sum(Payment.amount), 0)).where(
            Payment.invoice_id.is_not(None)
        )
        if since is not None:
            stmt = stmt.where(Payment.created_at >= since)
        return micro_to_usdt(await session.scalar(stmt) or 0)

    rev7 = await revenue(now - timedelta(days=7))
    rev30 = await revenue(now - timedelta(days=30))
    rev_total = await revenue()

    recent_rows = (
        await session.execute(
            select(Payment, Invoice.user_id)
            .outerjoin(Invoice, Payment.invoice_id == Invoice.id)
            .order_by(Payment.created_at.desc())
            .limit(5)
        )
    ).all()
    if recent_rows:
        recent = "\n".join(
            f"• {fmt_dt(p.created_at)} — {micro_to_usdt(p.amount)} USDT "
            f"({p.network.value}) — user {uid if uid else '?'}"
            for p, uid in recent_rows
        )
    else:
        recent = t("adm_no_payments", lang)

    await _edit_or_answer(
        callback,
        t(
            "adm_stats",
            lang,
            active_subs=active_subs or 0,
            pending=pending or 0,
            rev7=rev7,
            rev30=rev30,
            rev_total=rev_total,
            recent=recent,
        ),
        back_kb(lang),
    )
    await callback.answer()


# ------------------------------------------------------------- plan management


async def _show_plans(callback: CallbackQuery, session: AsyncSession, lang: str) -> None:
    plans = list((await session.scalars(select(Plan).order_by(Plan.duration_days))).all())
    await _edit_or_answer(callback, t("adm_plans_title", lang), plans_admin_kb(plans, lang))


@router.callback_query(AdminCb.filter(F.action == "plans"))
async def cb_plans(callback: CallbackQuery, session: AsyncSession, state: FSMContext, lang: str) -> None:
    await state.clear()
    await _show_plans(callback, session, lang)
    await callback.answer()


def _plan_text(plan: Plan, lang: str) -> str:
    status = t("adm_active", lang) if plan.is_active else t("adm_disabled", lang)
    return t(
        "adm_plan_view",
        lang,
        name=html.escape(plan.name),
        days=plan.duration_days,
        price=micro_to_usdt(plan.price_usdt),
        status=status,
    )


@router.callback_query(AdminCb.filter(F.action == "plan_view"))
async def cb_plan_view(
    callback: CallbackQuery, callback_data: AdminCb, session: AsyncSession, lang: str
) -> None:
    plan = await session.get(Plan, callback_data.arg)
    if plan is None:
        await callback.answer(t("adm_list_empty", lang), show_alert=True)
        return
    await _edit_or_answer(callback, _plan_text(plan, lang), plan_view_kb(plan.id, lang))
    await callback.answer()


@router.callback_query(AdminCb.filter(F.action == "plan_toggle"))
async def cb_plan_toggle(
    callback: CallbackQuery, callback_data: AdminCb, session: AsyncSession, user: User, lang: str
) -> None:
    plan = await session.get(Plan, callback_data.arg)
    if plan is None:
        await callback.answer(t("adm_list_empty", lang), show_alert=True)
        return
    plan.is_active = not plan.is_active
    await log_action(
        session, user.tg_id, "plan_toggle", {"plan_id": plan.id, "is_active": plan.is_active}
    )
    await session.commit()
    await _edit_or_answer(callback, _plan_text(plan, lang), plan_view_kb(plan.id, lang))
    await callback.answer(t("adm_saved", lang))


@router.callback_query(AdminCb.filter(F.action == "plan_new"))
async def cb_plan_new(callback: CallbackQuery, state: FSMContext, lang: str) -> None:
    await state.set_state(PlanCreate.name)
    await callback.message.answer(t("adm_ask_plan_name", lang))
    await callback.answer()


@router.message(PlanCreate.name, F.text)
async def plan_create_name(message: Message, state: FSMContext, lang: str) -> None:
    await state.update_data(name=message.text.strip()[:64])
    await state.set_state(PlanCreate.days)
    await message.answer(t("adm_ask_plan_days", lang))


@router.message(PlanCreate.days, F.text)
async def plan_create_days(message: Message, state: FSMContext, lang: str) -> None:
    try:
        days = int(message.text.strip())
        if days <= 0:
            raise ValueError
    except ValueError:
        await message.answer(t("adm_invalid_number", lang))
        return
    await state.update_data(days=days)
    await state.set_state(PlanCreate.price)
    await message.answer(t("adm_ask_plan_price", lang))


@router.message(PlanCreate.price, F.text)
async def plan_create_price(
    message: Message, state: FSMContext, session: AsyncSession, user: User, lang: str
) -> None:
    try:
        price = usdt_to_micro(message.text.strip())
    except ValueError:
        await message.answer(t("adm_invalid_number", lang))
        return
    data = await state.get_data()
    await state.clear()
    plan = Plan(
        name=data["name"], duration_days=data["days"], price_usdt=price, is_active=True
    )
    session.add(plan)
    await session.flush()
    await log_action(
        session,
        user.tg_id,
        "plan_create",
        {"plan_id": plan.id, "name": plan.name, "days": plan.duration_days, "price": price},
    )
    await session.commit()
    await message.answer(t("adm_saved", lang), reply_markup=back_kb(lang, "plans"))


@router.callback_query(AdminCb.filter(F.action.startswith("plan_edit_")))
async def cb_plan_edit(
    callback: CallbackQuery, callback_data: AdminCb, state: FSMContext, lang: str
) -> None:
    field = callback_data.action.removeprefix("plan_edit_")  # name | days | price
    await state.set_state(PlanEdit.value)
    await state.update_data(plan_id=callback_data.arg, field=field)
    prompt = {
        "name": "adm_ask_plan_name",
        "days": "adm_ask_plan_days",
        "price": "adm_ask_plan_price",
    }[field]
    await callback.message.answer(t(prompt, lang))
    await callback.answer()


@router.message(PlanEdit.value, F.text)
async def plan_edit_value(
    message: Message, state: FSMContext, session: AsyncSession, user: User, lang: str
) -> None:
    data = await state.get_data()
    plan = await session.get(Plan, data["plan_id"])
    if plan is None:
        await state.clear()
        await message.answer(t("adm_list_empty", lang))
        return
    field = data["field"]
    raw = message.text.strip()
    try:
        if field == "name":
            plan.name = raw[:64]
        elif field == "days":
            days = int(raw)
            if days <= 0:
                raise ValueError
            plan.duration_days = days
        else:
            plan.price_usdt = usdt_to_micro(raw)
    except ValueError:
        await message.answer(t("adm_invalid_number", lang))
        return
    await state.clear()
    await log_action(
        session, user.tg_id, "plan_edit", {"plan_id": plan.id, "field": field, "value": raw}
    )
    await session.commit()
    await message.answer(t("adm_saved", lang), reply_markup=back_kb(lang, "plans"))


# ----------------------------------------------------------- member management


@router.callback_query(AdminCb.filter(F.action == "members"))
async def cb_members(callback: CallbackQuery, state: FSMContext, lang: str) -> None:
    await state.clear()
    await _edit_or_answer(callback, t("adm_members_title", lang), members_kb(lang))
    await callback.answer()


def _member_rows(rows: list[tuple[Subscription, User]]) -> str:
    lines = []
    for sub, u in rows:
        uname = f"@{u.username}" if u.username else "—"
        lines.append(f"• <code>{u.tg_id}</code> {html.escape(uname)} → {fmt_dt(sub.expires_at)}")
    return "\n".join(lines)


@router.callback_query(AdminCb.filter(F.action.in_({"members_active", "members_expired"})))
async def cb_member_list(
    callback: CallbackQuery, callback_data: AdminCb, session: AsyncSession, lang: str
) -> None:
    now = utcnow()
    active = callback_data.action == "members_active"
    stmt = (
        select(Subscription, User)
        .join(User, Subscription.user_id == User.tg_id)
        .limit(30)
    )
    if active:
        stmt = stmt.where(Subscription.is_active.is_(True), Subscription.expires_at > now)
        stmt = stmt.order_by(Subscription.expires_at.asc())
        title = t("adm_active_title", lang)
    else:
        stmt = stmt.where(
            (Subscription.is_active.is_(False)) | (Subscription.expires_at <= now)
        )
        stmt = stmt.order_by(Subscription.expires_at.desc())
        title = t("adm_expired_title", lang)

    rows = (await session.execute(stmt)).all()
    body = _member_rows(rows) if rows else t("adm_list_empty", lang)
    await _edit_or_answer(
        callback,
        t("adm_list_header", lang, title=title, rows=body),
        back_kb(lang, "members"),
    )
    await callback.answer()


@router.callback_query(AdminCb.filter(F.action == "member_search"))
async def cb_member_search(callback: CallbackQuery, state: FSMContext, lang: str) -> None:
    await state.set_state(MemberSearch.query)
    await callback.message.answer(t("adm_search_prompt", lang))
    await callback.answer()


async def _member_card(session: AsyncSession, target: User, lang: str) -> str:
    sub = await session.get(Subscription, target.tg_id)
    now = utcnow()
    if sub is None:
        status, expires = "—", "—"
    elif sub.is_active and sub.expires_at > now:
        status, expires = t("adm_active", lang), fmt_dt(sub.expires_at)
    else:
        status, expires = t("adm_disabled", lang), fmt_dt(sub.expires_at)
    uname = f"@{target.username}" if target.username else "—"
    return t(
        "adm_member_card",
        lang,
        tg_id=target.tg_id,
        username=html.escape(uname),
        language=target.language,
        status=status,
        expires=expires,
    )


@router.message(MemberSearch.query, F.text)
async def member_search_query(
    message: Message, state: FSMContext, session: AsyncSession, lang: str
) -> None:
    raw = message.text.strip()
    target: User | None = None
    if raw.lstrip("-").isdigit():
        target = await session.get(User, int(raw))
    else:
        uname = raw.lstrip("@").lower()
        target = await session.scalar(
            select(User).where(func.lower(User.username) == uname).limit(1)
        )
    if target is None:
        await message.answer(t("adm_user_not_found", lang))
        return
    await state.clear()
    await message.answer(
        await _member_card(session, target, lang),
        reply_markup=member_view_kb(target.tg_id, lang),
    )


@router.callback_query(AdminCb.filter(F.action.in_({"grant", "revoke"})))
async def cb_grant_revoke(
    callback: CallbackQuery, callback_data: AdminCb, state: FSMContext, lang: str
) -> None:
    await state.set_state(DaysInput.days)
    await state.update_data(target=callback_data.arg, mode=callback_data.action)
    await callback.message.answer(t("adm_ask_days", lang))
    await callback.answer()


@router.message(DaysInput.days, F.text)
async def days_input(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    bot: Bot,
    user: User,
    lang: str,
) -> None:
    try:
        days = int(message.text.strip())
        if days <= 0:
            raise ValueError
    except ValueError:
        await message.answer(t("adm_invalid_number", lang))
        return
    data = await state.get_data()
    await state.clear()
    target_id: int = data["target"]
    mode: str = data["mode"]
    target_user = await session.get(User, target_id)

    if mode == "grant":
        expires = await extend_subscription(session, target_id, days)
        await log_action(session, user.tg_id, "grant_days", {"target": target_id, "days": days})
        await session.commit()
        target_lang = target_user.language if target_user else settings.default_language
        await safe_send(bot, target_id, t("sub_granted", target_lang, expires=fmt_dt(expires)))
        try:
            link = await create_invite_link(bot)
            await safe_send(
                bot, target_id, t("invite_fresh", target_lang, link=link),
                disable_web_page_preview=True,
            )
        except TelegramAPIError as exc:
            logger.warning("invite link for manual grant failed: {}", exc)
        await message.answer(
            t("adm_granted", lang, days=days, tg_id=target_id, expires=fmt_dt(expires)),
            reply_markup=back_kb(lang, "members"),
        )
    else:
        result = await reduce_subscription(session, target_id, days)
        if result is None:
            await message.answer(t("adm_no_sub", lang), reply_markup=back_kb(lang, "members"))
            return
        expires, still_active = result
        await log_action(session, user.tg_id, "revoke_days", {"target": target_id, "days": days})
        await session.commit()
        if not still_active:
            await kick_from_channel(bot, target_id)
        await message.answer(
            t("adm_revoked", lang, days=days, tg_id=target_id, expires=fmt_dt(expires)),
            reply_markup=back_kb(lang, "members"),
        )


# ------------------------------------------------------------------- broadcast


@router.callback_query(AdminCb.filter(F.action == "broadcast"))
async def cb_broadcast(callback: CallbackQuery, state: FSMContext, lang: str) -> None:
    await state.set_state(Broadcast.content)
    await callback.message.answer(t("adm_broadcast_prompt", lang))
    await callback.answer()


@router.message(Broadcast.content)
async def broadcast_content(
    message: Message, state: FSMContext, session: AsyncSession, lang: str
) -> None:
    count = await session.scalar(select(func.count()).select_from(User))
    await state.update_data(chat_id=message.chat.id, message_id=message.message_id)
    await state.set_state(Broadcast.confirm)
    await message.answer(
        t("adm_broadcast_confirm", lang, count=count or 0),
        reply_markup=broadcast_confirm_kb(lang),
    )


@router.callback_query(Broadcast.confirm, AdminCb.filter(F.action == "bc_cancel"))
async def broadcast_cancel(callback: CallbackQuery, state: FSMContext, lang: str) -> None:
    await state.clear()
    await _edit_or_answer(callback, t("adm_cancelled", lang), panel_kb(lang))
    await callback.answer()


@router.callback_query(Broadcast.confirm, AdminCb.filter(F.action == "bc_send"))
async def broadcast_send(
    callback: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    bot: Bot,
    user: User,
    lang: str,
) -> None:
    data = await state.get_data()
    await state.clear()
    await callback.answer()
    await _edit_or_answer(callback, t("adm_broadcast_running", lang), None)

    ids = list((await session.scalars(select(User.tg_id))).all())
    sent = failed = 0
    for uid in ids:
        try:
            await bot.copy_message(uid, data["chat_id"], data["message_id"])
            sent += 1
        except TelegramRetryAfter as exc:
            await asyncio.sleep(exc.retry_after)
            try:
                await bot.copy_message(uid, data["chat_id"], data["message_id"])
                sent += 1
            except TelegramAPIError:
                failed += 1
        except TelegramAPIError:
            failed += 1
        await asyncio.sleep(0.05)  # ~20 msg/s, under Telegram's global limit

    await log_action(session, user.tg_id, "broadcast", {"sent": sent, "failed": failed})
    await session.commit()
    await callback.message.answer(
        t("adm_broadcast_done", lang, sent=sent, failed=failed),
        reply_markup=panel_kb(lang),
    )


# ---------------------------------------------------------------------- export


@router.callback_query(AdminCb.filter(F.action == "export"))
async def cb_export(callback: CallbackQuery, lang: str) -> None:
    await _edit_or_answer(callback, t("adm_export_title", lang), export_kb(lang))
    await callback.answer()


def _csv_bytes(header: list[str], rows: list[list]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(header)
    writer.writerows(rows)
    return buf.getvalue().encode("utf-8-sig")  # BOM so Excel opens UTF-8 correctly


@router.callback_query(AdminCb.filter(F.action == "exp_payments"))
async def cb_export_payments(
    callback: CallbackQuery, session: AsyncSession, user: User, lang: str
) -> None:
    rows = (
        await session.execute(
            select(Payment, Invoice.user_id)
            .outerjoin(Invoice, Payment.invoice_id == Invoice.id)
            .order_by(Payment.created_at.asc())
        )
    ).all()
    data = _csv_bytes(
        ["id", "created_at", "network", "amount_usdt", "tx_hash", "from_address", "invoice_id", "user_tg_id"],
        [
            [
                p.id,
                p.created_at.isoformat(),
                p.network.value,
                micro_to_usdt(p.amount),
                p.tx_hash,
                p.from_address or "",
                p.invoice_id or "",
                uid or "",
            ]
            for p, uid in rows
        ],
    )
    await log_action(session, user.tg_id, "export_payments", {"rows": len(rows)})
    await session.commit()
    await callback.message.answer_document(
        BufferedInputFile(data, filename="payments.csv")
    )
    await callback.answer()


@router.callback_query(AdminCb.filter(F.action == "exp_subs"))
async def cb_export_subs(
    callback: CallbackQuery, session: AsyncSession, user: User, lang: str
) -> None:
    rows = (
        await session.execute(
            select(User, Subscription)
            .outerjoin(Subscription, Subscription.user_id == User.tg_id)
            .order_by(User.created_at.asc())
        )
    ).all()
    now = utcnow()
    data = _csv_bytes(
        ["tg_id", "username", "language", "joined_at", "sub_expires_at", "sub_active", "days_left"],
        [
            [
                u.tg_id,
                u.username or "",
                u.language,
                u.created_at.isoformat(),
                sub.expires_at.isoformat() if sub else "",
                (sub.is_active and sub.expires_at > now) if sub else False,
                max(0, (sub.expires_at - now).days) if sub else "",
            ]
            for u, sub in rows
        ],
    )
    await log_action(session, user.tg_id, "export_subscribers", {"rows": len(rows)})
    await session.commit()
    await callback.message.answer_document(
        BufferedInputFile(data, filename="subscribers.csv")
    )
    await callback.answer()
