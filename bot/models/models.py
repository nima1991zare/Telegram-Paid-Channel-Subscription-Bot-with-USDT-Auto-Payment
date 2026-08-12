"""SQLAlchemy 2.0 models.

Money columns (`price_usdt`, `amount_expected`, `unique_amount`,
`amount_received`, `Payment.amount`) are stored as **integer micro-USDT**
(1 USDT = 1_000_000) — see bot/utils.py. This is exact, portable between
SQLite and Postgres, and maps 1:1 to on-chain units (both chains use 6
decimals for USDT).
"""

from __future__ import annotations

import enum
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class InvoiceStatus(str, enum.Enum):
    PENDING = "pending"
    PARTIAL = "partial"  # underpaid; waiting for top-up
    PAID = "paid"
    EXPIRED = "expired"


class Network(str, enum.Enum):
    TRC20 = "TRC20"
    TON = "TON"


class User(Base):
    __tablename__ = "users"

    tg_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    language: Mapped[str] = mapped_column(String(5), default="en")
    created_at: Mapped[datetime] = mapped_column(DateTime)


class Plan(Base):
    __tablename__ = "plans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    duration_days: Mapped[int] = mapped_column(Integer)
    price_usdt: Mapped[int] = mapped_column(BigInteger)  # micro-USDT
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class Invoice(Base):
    __tablename__ = "invoices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.tg_id"), index=True)
    plan_id: Mapped[int] = mapped_column(Integer, ForeignKey("plans.id"))
    amount_expected: Mapped[int] = mapped_column(BigInteger)  # plan price, micro-USDT
    unique_amount: Mapped[int] = mapped_column(BigInteger, index=True)  # price + unique suffix
    amount_received: Mapped[int] = mapped_column(BigInteger, default=0)
    network: Mapped[Network] = mapped_column(Enum(Network, native_enum=False, length=10))
    address: Mapped[str] = mapped_column(String(128))
    from_address: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status: Mapped[InvoiceStatus] = mapped_column(
        Enum(InvoiceStatus, native_enum=False, length=10),
        default=InvoiceStatus.PENDING,
        index=True,
    )
    tx_hash: Mapped[str | None] = mapped_column(String(128), unique=True, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Payment(Base):
    """Every observed on-chain transfer that we credited (or failed to match).

    The UNIQUE constraint on tx_hash is the idempotency anchor for the
    payment poller: an already-processed transaction can never be credited twice.
    """

    __tablename__ = "payments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    invoice_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("invoices.id"), nullable=True, index=True
    )
    tx_hash: Mapped[str] = mapped_column(String(128), unique=True)
    amount: Mapped[int] = mapped_column(BigInteger)  # micro-USDT
    network: Mapped[Network] = mapped_column(Enum(Network, native_enum=False, length=10))
    from_address: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime)


class Subscription(Base):
    __tablename__ = "subscriptions"

    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.tg_id"), primary_key=True, autoincrement=False
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    reminder_3d_sent: Mapped[bool] = mapped_column(Boolean, default=False)
    reminder_1d_sent: Mapped[bool] = mapped_column(Boolean, default=False)


class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    admin_id: Mapped[int] = mapped_column(BigInteger, index=True)
    action: Mapped[str] = mapped_column(String(64))
    payload: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON string
    timestamp: Mapped[datetime] = mapped_column(DateTime, index=True)
