# subgate

Telegram paid-channel subscription bot with **fully automated on-chain USDT payments**.

User pays USDT (TRON TRC-20 or TON) → bot verifies the transfer on-chain
(**watch-only, no private keys**) → bot sends a single-use invite link to your
private channel → bot tracks expiry, sends renewal reminders and auto-kicks
expired members. The owner manages everything from inside the bot.

**Stack:** Python 3.11+ · aiogram v3 · SQLAlchemy 2.0 (async, SQLite→Postgres drop-in) ·
APScheduler · httpx · loguru · Docker

**Languages:** English + فارسی (user-selectable, RTL-safe)

---

## 15-minute setup guide

### 1. Create the bot (2 min)

1. Open [@BotFather](https://t.me/BotFather) → `/newbot` → pick a name and username.
2. Copy the token → this is `BOT_TOKEN`.

### 2. Prepare the private channel (3 min)

1. Create a **private** channel (or use an existing one).
2. Add your bot as **Administrator** with at least:
   - ✅ *Invite users via link*
   - ✅ *Ban users* (needed to kick expired members)
3. Get the channel ID: forward any post from the channel to
   [@userinfobot](https://t.me/userinfobot) — the "forwarded from chat" ID
   (starts with `-100`) is your `CHANNEL_ID`.
4. Get your own numeric user ID from @userinfobot → put it into `ADMIN_IDS`.

### 3. Get API keys (3 min)

- **TronGrid** (TRC-20): sign up at [trongrid.io](https://www.trongrid.io/),
  create a free API key → `TRONGRID_API_KEY`.
- **TON Center** (TON): message [@tonapibot](https://t.me/tonapibot) to get a
  free API key → `TONCENTER_API_KEY`.

Both work without keys for light testing, but keys give much higher rate limits.

### 4. Configure (2 min)

```bash
cp .env.example .env
# edit .env: BOT_TOKEN, ADMIN_IDS, CHANNEL_ID, TRON_ADDRESS, TON_ADDRESS, API keys
```

`TRON_ADDRESS` / `TON_ADDRESS` are your **receiving wallet addresses** — plain
strings. The bot never asks for, stores, or uses private keys. Leave one empty
to disable that network.

### 5. Run (5 min)

```bash
docker compose up -d --build          # start the bot
docker compose run --rm bot python seed.py   # create 3 default plans
docker compose logs -f bot            # watch the logs
```

Without Docker:

```bash
python -m venv .venv && .venv/Scripts/activate   # or source .venv/bin/activate
pip install -r requirements.txt
python seed.py
python main.py
```

Open your bot, hit `/start`, buy a plan with a small custom-priced test plan,
and check `/admin` for the panel.

---

## How payment matching works

TRC-20 transfers have **no memo/comment field**, so you cannot tell which
customer sent which payment… unless the *amount itself* carries the identity.

1. When a user opens an invoice, the bot takes the plan price and adds a
   **unique random 3-decimal suffix**: a 10 USDT plan becomes e.g. `10.013`.
   The suffix is guaranteed unique among all *open* invoices on that network,
   so an incoming transfer of `10.013` USDT can belong to exactly one invoice.
2. A background poller (every 30 s) reads confirmed incoming USDT transfers:
   - TRON: TronGrid `/v1/accounts/{addr}/transactions/trc20?only_confirmed=true`
   - TON: TON Center v3 `/jetton/transfers?owner_address=…&direction=in`
     (strictly filtered by the official USDT jetton master — scam tokens are ignored)
3. Matching pipeline (first hit wins):
   1. **Idempotency guard** — every seen tx hash is stored with a UNIQUE
      constraint; a transfer can never be credited twice, even across restarts
      or poller races.
   2. **TON comment** — if the transfer comment contains `INV-<id>`, it is
      matched to that invoice directly (works even if the amount is off).
   3. **Unique amount** — fractional part of the transfer == fractional part of
      an open invoice → that invoice. Covers exact, over- *and* underpayment.
   4. **Same-sender top-up** — additional transfers from a wallet that already
      partially paid an invoice are credited to the same invoice.
   5. **Late payment** — an exact match against an invoice that expired less
      than 48 h ago is still credited (user paid after the 30-min window).
   6. Otherwise the transfer is stored as *unmatched* and all admins are
      notified so they can credit the user manually.
4. Edge cases:
   - **Underpayment** → invoice goes to `partial`, user is asked to top up the
     remainder *from the same wallet*.
   - **Overpayment** → accepted, subscription activated normally.
   - **Duplicate tx** → impossible to double-credit (UNIQUE tx hash).
5. On full payment: invoice → `paid`, subscription extended (stacking on top of
   any remaining time), and a **single-use invite link** (`member_limit=1`,
   1 hour validity) is generated via the Bot API and sent to the user.

### Why amounts are stored as integers

All USDT amounts are stored as integer **micro-USDT** (1 USDT = 1 000 000).
Both TRC-20 USDT and TON USDT use 6 decimals, so DB values map 1:1 to on-chain
units — no floating point, no rounding bugs, portable between SQLite and Postgres.

---

## Architecture notes

```
main.py                 wiring: logging, DB, middlewares, routers, scheduler
bot/
  config.py             pydantic-settings (.env)
  db.py                 async engine + session factory (SQLite/Postgres)
  models/               users, plans, invoices, payments, subscriptions, audit_log
  middlewares.py        per-update DB session + user upsert + language
  i18n.py + locales/    JSON string tables (en, fa)
  keyboards/            inline keyboards + CallbackData factories
  handlers/
    user.py             /start, buy flow, /status, /language
    admin.py            /admin: stats, plans, members, broadcast, export (+audit)
    errors.py           global error handler (friendly msg, details to log)
  services/
    payments.py         invoice creation + the matching engine (core logic)
    tron.py / ton.py    watch-only blockchain API clients
    subscriptions.py    extend/reduce, invite links, kick (ban+unban)
    qr.py, audit.py
  jobs/
    poller.py           poll transfers every 30 s (max_instances=1)
    expiry.py           invoice expiry (1 min), subs expiry + reminders (5 min)
```

Design decisions worth knowing:

- **Watch-only by construction** — the codebase contains no signing code and no
  key handling at all; the only chain interaction is HTTP GET.
- **Idempotent crediting** — the `payments.tx_hash` UNIQUE constraint is the
  single source of truth for "already processed". The poller also runs with
  `max_instances=1`, so overlap can't happen in the first place.
- **Kick ≠ ban** — expiry does `ban_chat_member` + `unban_chat_member`, so the
  user is removed but can rejoin with a fresh invite link after renewing.
- **Rate limits** — max 3 open invoices per user; broadcast paced at ~20 msg/s
  with `RetryAfter` handling.
- **Postgres swap** — change `DB_URL` to `postgresql+asyncpg://…` and add
  `asyncpg` to requirements. No code changes needed.

---

## FAQ

**Q: The user paid but nothing happened.**
Check `docker compose logs -f bot`. Most common causes: wrong
`TRON_ADDRESS`/`TON_ADDRESS`, or the transfer amount differs from the invoice
amount *and* has no matching fractional part — in that case admins receive an
"unmatched transfer" alert and can credit the user via
*Admin → Members → Search → Grant days*.

**Q: What if a user pays slightly the wrong amount (e.g. 10.012 instead of 10.013)?**
It can't be matched automatically (that's the point of unique amounts).
Admins get an unmatched-transfer notification with the tx hash and sender, and
can grant days manually. In practice wallets copy-paste exact amounts and this
is rare.

**Q: What about exchange withdrawals that deduct fees from the amount?**
Same as above — advise users to send from a personal wallet, or on TON to
include the `INV-…` comment, which matches regardless of amount and triggers
the top-up flow for the difference.

**Q: Invite link didn't arrive after payment.**
The subscription is still recorded. Ensure the bot is a channel admin with
*Invite users via link*; the user can request a fresh link via
*My subscription → Get invite link*, and admins are alerted when link creation fails.

**Q: Auto-kick doesn't work.**
The bot needs the *Ban users* admin right in the channel. Also note admins/owner
of the channel cannot be kicked by the bot.

**Q: How do I change plan prices?**
`/admin → Plans → (pick plan) → Edit price`. Existing invoices keep their old
amount; new invoices use the new price.

**Q: Can I run both networks or only one?**
Either. Leave `TRON_ADDRESS` or `TON_ADDRESS` empty to hide that network from
the payment menu.

**Q: How many confirmations are required?**
1 (TronGrid `only_confirmed=true` returns solidity-confirmed transactions;
TON Center returns transfers already included in blocks — TON finality is seconds).

**Q: Is my money safe if the server is hacked?**
Funds — yes: the server only ever *reads* public blockchain data. An attacker
could at worst mess with the bot/DB, never with your wallet.

---

## Security notes

- No private keys anywhere — receiving addresses are plain `.env` strings.
- Strict USDT contract/jetton-master filtering (scam tokens can't be credited).
- Max 3 open invoices per user (anti-spam).
- All admin actions are recorded in the `audit_log` table.
- `.env` and `data/` are git-ignored and docker-ignored.

---

## 🤖 Continue with a new AI — Handoff (2026-11-08)
- **What:** Paid Telegram-channel subscriptions via on-chain USDT (TRON/TON), watch-only.
- **Built with:** Python 3.11 + aiogram v3 + SQLAlchemy async + APScheduler + httpx + Docker. Dockerized.
- **Run:** copy `.env.example` → `.env` and fill it (see `Desktop/ALL-SECRETS.md` for which keys), then `docker compose up -d` (or `pip install -r requirements.txt && python main.py`).
- **⚠️ Do NOT touch / never commit:** `.env` (BOT_TOKEN, API keys), `data/` (SQLite DB + media). No live secrets are committed — only `.env.example` templates ship.

---

### Built by Nima Zare

**Nima Zare** — Full-Stack Developer & Product Builder · Shiraz, Iran · remote worldwide

- Portfolio: [nimabuild.podu.dev](https://nimabuild.podu.dev/)
- GitHub: [@nima1991zare](https://github.com/nima1991zare)
- LinkedIn: [nima-zare-dev](https://www.linkedin.com/in/nima-zare-dev/)
- Email: nima1991zare@gmail.com
