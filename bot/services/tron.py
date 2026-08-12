"""TronGrid client — reads confirmed incoming USDT (TRC-20) transfers.

Watch-only: the bot only READS the chain. `only_confirmed=true` means the
transaction is confirmed by solidity nodes (>= 1 confirmation).
"""

from __future__ import annotations

import httpx
from loguru import logger

from bot.config import settings
from bot.models import Network
from bot.services.payments import Transfer


async def fetch_tron_transfers(client: httpx.AsyncClient) -> list[Transfer]:
    url = f"{settings.trongrid_base_url}/v1/accounts/{settings.tron_address}/transactions/trc20"
    params = {
        "only_to": "true",
        "only_confirmed": "true",
        "limit": 50,
        "contract_address": settings.tron_usdt_contract,
    }
    headers = {}
    if settings.trongrid_api_key:
        headers["TRON-PRO-API-KEY"] = settings.trongrid_api_key

    resp = await client.get(url, params=params, headers=headers)
    resp.raise_for_status()
    payload = resp.json()

    transfers: list[Transfer] = []
    for tx in payload.get("data", []):
        try:
            if tx.get("type") != "Transfer":
                continue
            if tx.get("to") != settings.tron_address:
                continue
            token = tx.get("token_info") or {}
            if token.get("address") and token["address"] != settings.tron_usdt_contract:
                continue
            amount = int(tx["value"])  # already in 6-decimal units == micro-USDT
            if amount <= 0:
                continue
            transfers.append(
                Transfer(
                    network=Network.TRC20,
                    tx_hash=tx["transaction_id"],
                    from_address=tx.get("from", ""),
                    amount=amount,
                    comment=None,  # TRC-20 transfers have no memo
                )
            )
        except (KeyError, ValueError, TypeError) as exc:
            logger.warning("skipping malformed TRON tx: {} ({})", tx, exc)
    return transfers
