"""TON Center (v3) client — reads incoming USDT jetton transfers.

Watch-only. Transfers returned by the API are already included in blocks
(TON has fast finality, i.e. >= 1 confirmation).

Security note: we strictly filter by the USDT jetton master address so that
scam jettons with matching amounts can never be credited as payments.
"""

from __future__ import annotations

import base64
import re

import httpx
from loguru import logger

from bot.config import settings
from bot.models import Network
from bot.services.payments import Transfer

_COMMENT_REF_RE = re.compile(rb"INV-\d+")


def friendly_to_raw(addr: str) -> str:
    """Normalize a TON address (friendly base64 or raw '0:<hex>') to raw form."""
    addr = addr.strip()
    if ":" in addr:
        return addr.lower()
    data = base64.urlsafe_b64decode(addr + "=" * (-len(addr) % 4))
    if len(data) < 34:
        raise ValueError(f"invalid TON address: {addr!r}")
    workchain = int.from_bytes(data[1:2], "big", signed=True)
    return f"{workchain}:{data[2:34].hex()}"


def _extract_comment(item: dict) -> str | None:
    """Best-effort extraction of the transfer text comment (invoice reference)."""
    # Some API responses expose a decoded comment directly.
    comment = item.get("comment")
    if isinstance(comment, str) and comment:
        return comment
    # Otherwise scan the raw forward payload bytes for our "INV-<id>" marker.
    payload_b64 = item.get("forward_payload")
    if isinstance(payload_b64, str) and payload_b64:
        try:
            raw = base64.b64decode(payload_b64 + "=" * (-len(payload_b64) % 4))
        except Exception:  # noqa: BLE001
            return None
        m = _COMMENT_REF_RE.search(raw)
        if m:
            return m.group(0).decode("ascii")
    return None


async def fetch_ton_transfers(client: httpx.AsyncClient) -> list[Transfer]:
    url = f"{settings.toncenter_base_url}/jetton/transfers"
    params = {
        "owner_address": settings.ton_address,
        "direction": "in",
        "limit": 50,
        "sort": "desc",
    }
    headers = {}
    if settings.toncenter_api_key:
        headers["X-API-Key"] = settings.toncenter_api_key

    resp = await client.get(url, params=params, headers=headers)
    resp.raise_for_status()
    payload = resp.json()

    usdt_master_raw = friendly_to_raw(settings.ton_usdt_master)
    our_address_raw = friendly_to_raw(settings.ton_address)

    transfers: list[Transfer] = []
    for item in payload.get("jetton_transfers", []):
        try:
            master = item.get("jetton_master", "")
            if friendly_to_raw(master) != usdt_master_raw:
                continue  # not USDT — ignore scam/other jettons
            destination = item.get("destination", "")
            if destination and friendly_to_raw(destination) != our_address_raw:
                continue
            amount = int(item["amount"])  # USDT jetton uses 6 decimals == micro-USDT
            if amount <= 0:
                continue
            transfers.append(
                Transfer(
                    network=Network.TON,
                    tx_hash=item["transaction_hash"],
                    from_address=item.get("source", "") or "",
                    amount=amount,
                    comment=_extract_comment(item),
                )
            )
        except (KeyError, ValueError, TypeError) as exc:
            logger.warning("skipping malformed TON transfer: {} ({})", item, exc)
    return transfers
