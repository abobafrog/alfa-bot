"""SQLAlchemy-модели. Таблицы: users, connections, encrypted_sessions,
portfolio_snapshots, alerts.

ВАЖНО: ни в одной таблице нет логина/пароля/OTP. В encrypted_sessions хранится
только зашифрованный AES-256-GCM blob (nonce + ciphertext)."""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (BigInteger, Boolean, DateTime, ForeignKey, LargeBinary,
                        Numeric, String, func)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tg_user_id: Mapped[int] = mapped_column(BigInteger, unique=True, index=True)
    username: Mapped[str | None] = mapped_column(String)
    plan: Mapped[str] = mapped_column(String, default="free")
    # --- настройки уведомлений ---
    notify_moves: Mapped[bool] = mapped_column(Boolean, default=True,
                                               server_default="true")
    notify_threshold: Mapped[float] = mapped_column(Numeric(6, 2), default=5.0,
                                                    server_default="5.0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                                 server_default=func.now())

    connections: Mapped[list["Connection"]] = relationship(back_populates="user")


class Connection(Base):
    __tablename__ = "connections"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True,
                                          default=uuid.uuid4)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"),
                                         index=True)
    broker: Mapped[str] = mapped_column(String, default="alfa")
    connector: Mapped[str] = mapped_column(String, default="alfa_stub")
    # pending | running | active | failed | revoked | expired
    status: Mapped[str] = mapped_column(String, default="pending", index=True)
    live_view_url: Mapped[str | None] = mapped_column(String)
    error: Mapped[str | None] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                                 server_default=func.now())
    connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    user: Mapped["User"] = relationship(back_populates="connections")
    session: Mapped["EncryptedSession"] = relationship(
        back_populates="connection", uselist=False, cascade="all, delete-orphan")


class EncryptedSession(Base):
    __tablename__ = "encrypted_sessions"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    connection_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("connections.id", ondelete="CASCADE"), unique=True, index=True)
    algo: Mapped[str] = mapped_column(String, default="AES-256-GCM")
    nonce: Mapped[bytes] = mapped_column(LargeBinary)
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary)   # включает GCM tag
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                                 server_default=func.now())

    connection: Mapped["Connection"] = relationship(back_populates="session")


class PortfolioSnapshot(Base):
    __tablename__ = "portfolio_snapshots"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    connection_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("connections.id", ondelete="CASCADE"), index=True)
    total_value: Mapped[float] = mapped_column(Numeric(20, 2))
    currency: Mapped[str] = mapped_column(String, default="RUB")
    profit_loss: Mapped[float] = mapped_column(Numeric(20, 2), default=0)
    positions: Mapped[list] = mapped_column(JSONB, default=list)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                                  server_default=func.now())


class Alert(Base):
    __tablename__ = "alerts"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"),
                                         index=True)
    type: Mapped[str] = mapped_column(String)
    payload: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                                 server_default=func.now())
