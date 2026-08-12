"""Inline keyboards + callback data for the admin panel."""

from __future__ import annotations

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot.i18n import t
from bot.models import Plan
from bot.utils import micro_to_usdt


class AdminCb(CallbackData, prefix="adm"):
    action: str
    arg: int = 0


def panel_kb(lang: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=t("adm_btn_stats", lang), callback_data=AdminCb(action="stats"))
    kb.button(text=t("adm_btn_plans", lang), callback_data=AdminCb(action="plans"))
    kb.button(text=t("adm_btn_members", lang), callback_data=AdminCb(action="members"))
    kb.button(text=t("adm_btn_broadcast", lang), callback_data=AdminCb(action="broadcast"))
    kb.button(text=t("adm_btn_export", lang), callback_data=AdminCb(action="export"))
    kb.adjust(2, 2, 1)
    return kb.as_markup()


def back_kb(lang: str, action: str = "panel") -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=t("btn_back", lang), callback_data=AdminCb(action=action))
    return kb.as_markup()


def plans_admin_kb(plans: list[Plan], lang: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for plan in plans:
        flag = "" if plan.is_active else " 🚫"
        kb.button(
            text=f"{plan.name} · {plan.duration_days}d · {micro_to_usdt(plan.price_usdt)} USDT{flag}",
            callback_data=AdminCb(action="plan_view", arg=plan.id),
        )
    kb.button(text=t("adm_btn_new_plan", lang), callback_data=AdminCb(action="plan_new"))
    kb.button(text=t("btn_back", lang), callback_data=AdminCb(action="panel"))
    kb.adjust(1)
    return kb.as_markup()


def plan_view_kb(plan_id: int, lang: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=t("adm_btn_toggle", lang), callback_data=AdminCb(action="plan_toggle", arg=plan_id))
    kb.button(text=t("adm_btn_edit_name", lang), callback_data=AdminCb(action="plan_edit_name", arg=plan_id))
    kb.button(text=t("adm_btn_edit_days", lang), callback_data=AdminCb(action="plan_edit_days", arg=plan_id))
    kb.button(text=t("adm_btn_edit_price", lang), callback_data=AdminCb(action="plan_edit_price", arg=plan_id))
    kb.button(text=t("btn_back", lang), callback_data=AdminCb(action="plans"))
    kb.adjust(1, 2, 1, 1)
    return kb.as_markup()


def members_kb(lang: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=t("adm_btn_active_list", lang), callback_data=AdminCb(action="members_active"))
    kb.button(text=t("adm_btn_expired_list", lang), callback_data=AdminCb(action="members_expired"))
    kb.button(text=t("adm_btn_search", lang), callback_data=AdminCb(action="member_search"))
    kb.button(text=t("btn_back", lang), callback_data=AdminCb(action="panel"))
    kb.adjust(2, 1, 1)
    return kb.as_markup()


def member_view_kb(tg_id: int, lang: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=t("adm_btn_grant", lang), callback_data=AdminCb(action="grant", arg=tg_id))
    kb.button(text=t("adm_btn_revoke", lang), callback_data=AdminCb(action="revoke", arg=tg_id))
    kb.button(text=t("btn_back", lang), callback_data=AdminCb(action="members"))
    kb.adjust(2, 1)
    return kb.as_markup()


def broadcast_confirm_kb(lang: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=t("adm_btn_confirm_send", lang), callback_data=AdminCb(action="bc_send"))
    kb.button(text=t("adm_btn_cancel", lang), callback_data=AdminCb(action="bc_cancel"))
    kb.adjust(2)
    return kb.as_markup()


def export_kb(lang: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=t("adm_btn_exp_payments", lang), callback_data=AdminCb(action="exp_payments"))
    kb.button(text=t("adm_btn_exp_subs", lang), callback_data=AdminCb(action="exp_subs"))
    kb.button(text=t("btn_back", lang), callback_data=AdminCb(action="panel"))
    kb.adjust(2, 1)
    return kb.as_markup()
