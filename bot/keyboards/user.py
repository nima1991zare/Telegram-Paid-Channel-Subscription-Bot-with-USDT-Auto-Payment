"""Inline keyboards + callback data factories for the user flow."""

from __future__ import annotations

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot.config import settings
from bot.i18n import LANGUAGES, t
from bot.models import Network, Plan
from bot.utils import micro_to_usdt


class MenuCb(CallbackData, prefix="menu"):
    action: str  # home | plans | status | language | invite


class PlanCb(CallbackData, prefix="plan"):
    plan_id: int


class NetCb(CallbackData, prefix="net"):
    plan_id: int
    network: str


class InvoiceCb(CallbackData, prefix="inv"):
    action: str  # cancel
    invoice_id: int


class LangCb(CallbackData, prefix="lang"):
    code: str


def main_menu_kb(lang: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=t("menu_plans", lang), callback_data=MenuCb(action="plans"))
    kb.button(text=t("menu_status", lang), callback_data=MenuCb(action="status"))
    kb.button(text=t("menu_language", lang), callback_data=MenuCb(action="language"))
    kb.adjust(1)
    return kb.as_markup()


def plans_kb(plans: list[Plan], lang: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for plan in plans:
        kb.button(
            text=f"{plan.name} — {micro_to_usdt(plan.price_usdt)} USDT",
            callback_data=PlanCb(plan_id=plan.id),
        )
    kb.button(text=t("btn_back", lang), callback_data=MenuCb(action="home"))
    kb.adjust(1)
    return kb.as_markup()


def networks_kb(plan_id: int, lang: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    if settings.tron_address:
        kb.button(
            text="USDT · TRON (TRC-20)",
            callback_data=NetCb(plan_id=plan_id, network=Network.TRC20.value),
        )
    if settings.ton_address:
        kb.button(
            text="USDT · TON",
            callback_data=NetCb(plan_id=plan_id, network=Network.TON.value),
        )
    kb.button(text=t("btn_back", lang), callback_data=MenuCb(action="plans"))
    kb.adjust(1)
    return kb.as_markup()


def invoice_kb(invoice_id: int, lang: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(
        text=t("btn_cancel_invoice", lang),
        callback_data=InvoiceCb(action="cancel", invoice_id=invoice_id),
    )
    return kb.as_markup()


def status_kb(lang: str, active: bool) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=t("btn_renew", lang), callback_data=MenuCb(action="plans"))
    if active:
        kb.button(text=t("btn_invite", lang), callback_data=MenuCb(action="invite"))
    kb.button(text=t("btn_back", lang), callback_data=MenuCb(action="home"))
    kb.adjust(1)
    return kb.as_markup()


def renew_kb(lang: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=t("btn_renew", lang), callback_data=MenuCb(action="plans"))
    return kb.as_markup()


def language_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for code, label in LANGUAGES.items():
        kb.button(text=label, callback_data=LangCb(code=code))
    kb.adjust(1)
    return kb.as_markup()
