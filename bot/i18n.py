"""Tiny JSON-file based i18n. Add a language by dropping bot/locales/<code>.json."""

from __future__ import annotations

import json
from pathlib import Path

from loguru import logger

LOCALES_DIR = Path(__file__).parent / "locales"
FALLBACK = "en"

LANGUAGES: dict[str, str] = {
    "en": "English 🇬🇧",
    "fa": "فارسی 🇮🇷",
}

_translations: dict[str, dict[str, str]] = {}

for file in LOCALES_DIR.glob("*.json"):
    _translations[file.stem] = json.loads(file.read_text(encoding="utf-8"))


def t(key: str, lang: str | None = None, **kwargs) -> str:
    """Translate `key` for `lang`, falling back to English, then to the key itself."""
    lang = lang or FALLBACK
    text = _translations.get(lang, {}).get(key) or _translations.get(FALLBACK, {}).get(key)
    if text is None:
        logger.warning("missing i18n key: {} ({})", key, lang)
        return key
    if kwargs:
        try:
            return text.format(**kwargs)
        except (KeyError, IndexError) as exc:
            logger.error("i18n format error for {} ({}): {}", key, lang, exc)
            return text
    return text
