"""Application configuration loaded from environment / .env file."""

from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All runtime configuration. See .env.example for documentation."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --- Telegram ---
    bot_token: str
    admin_ids: str = ""  # comma-separated Telegram user IDs
    channel_id: int  # private channel/group ID, e.g. -1001234567890

    # --- Receiving addresses (WATCH-ONLY, no private keys!) ---
    tron_address: str = ""
    ton_address: str = ""

    # --- Blockchain API keys ---
    trongrid_api_key: str = ""
    toncenter_api_key: str = ""

    # --- Database ---
    db_url: str = "sqlite+aiosqlite:///./data/bot.db"

    # --- Misc ---
    default_language: str = "en"

    # --- Advanced (sane defaults, rarely need changing) ---
    invoice_ttl_minutes: int = 30
    poll_interval_seconds: int = 30
    max_open_invoices: int = 3
    expired_grace_hours: int = 48
    trongrid_base_url: str = "https://api.trongrid.io"
    toncenter_base_url: str = "https://toncenter.com/api/v3"
    # Official USDT contracts (mainnet). Override only for testnets.
    tron_usdt_contract: str = "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t"
    ton_usdt_master: str = "EQCxE6mUtQJKFnGfaROTKOt1lZbDiiX1kCixRv7Nw2Id_sDs"

    @property
    def admin_id_list(self) -> list[int]:
        return [int(x) for x in self.admin_ids.replace(" ", "").split(",") if x]


settings = Settings()
