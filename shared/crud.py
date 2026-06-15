"""Простые операции с БД (используются ботом и воркером)."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Alert, Connection, PortfolioSnapshot, User


def upsert_user(db: Session, tg_user_id: int, username: str | None) -> User:
    user = db.scalar(select(User).where(User.tg_user_id == tg_user_id))
    if user is None:
        user = User(tg_user_id=tg_user_id, username=username)
        db.add(user)
        db.flush()
    elif username and user.username != username:
        user.username = username
    return user


def create_connection(db: Session, user_id: int, connector: str = "alfa",
                      live_view_url: str | None = None) -> Connection:
    conn = Connection(user_id=user_id, connector=connector, status="pending",
                      live_view_url=live_view_url)
    db.add(conn)
    db.flush()
    return conn


def get_connection(db: Session, connection_id: uuid.UUID | str) -> Connection | None:
    return db.get(Connection, _as_uuid(connection_id))


def get_active_connection(db: Session, tg_user_id: int) -> Connection | None:
    return db.scalar(
        select(Connection)
        .join(User, User.id == Connection.user_id)
        .where(User.tg_user_id == tg_user_id, Connection.status == "active")
        .order_by(Connection.connected_at.desc().nullslast())
    )


def get_open_connection(db: Session, tg_user_id: int) -> Connection | None:
    """Активное ИЛИ начатое (pending/running) подключение пользователя.

    Используется для правила «один пользователь — один счёт»: пока есть такое —
    второе подключение не создаётся."""
    return db.scalar(
        select(Connection)
        .join(User, User.id == Connection.user_id)
        .where(User.tg_user_id == tg_user_id,
               Connection.status.in_(["active", "pending", "running"]))
        .order_by(Connection.created_at.desc())
    )


def set_connection_status(db: Session, connection_id: uuid.UUID | str, status: str,
                          *, error: str | None = None,
                          connected: bool = False) -> None:
    conn = db.get(Connection, _as_uuid(connection_id))
    if conn is None:
        return
    conn.status = status
    conn.error = error
    if connected:
        conn.connected_at = datetime.now(timezone.utc)


def latest_snapshot(db: Session, connection_id: uuid.UUID | str) -> PortfolioSnapshot | None:
    return db.scalar(
        select(PortfolioSnapshot)
        .where(PortfolioSnapshot.connection_id == _as_uuid(connection_id))
        .order_by(PortfolioSnapshot.captured_at.desc())
    )


def first_snapshot(db: Session, connection_id: uuid.UUID | str) -> PortfolioSnapshot | None:
    """Самый ранний снимок — стартовое значение портфеля (для истории)."""
    return db.scalar(
        select(PortfolioSnapshot)
        .where(PortfolioSnapshot.connection_id == _as_uuid(connection_id))
        .order_by(PortfolioSnapshot.captured_at.asc())
    )


def save_snapshot(db: Session, connection_id: uuid.UUID | str, data: dict) -> None:
    db.add(PortfolioSnapshot(
        connection_id=_as_uuid(connection_id),
        total_value=data["portfolio_value"],
        currency=data["currency"],
        profit_loss=data["profit_loss"],
        positions=data["positions"],
    ))


def record_alert(db: Session, user_id: int, type_: str, payload: dict) -> None:
    db.add(Alert(user_id=user_id, type=type_, payload=payload))


def get_user(db: Session, tg_user_id: int) -> User | None:
    return db.scalar(select(User).where(User.tg_user_id == tg_user_id))


def update_notify(db: Session, tg_user_id: int, *, moves: bool | None = None,
                  threshold: float | None = None) -> User | None:
    user = db.scalar(select(User).where(User.tg_user_id == tg_user_id))
    if user is None:
        return None
    if moves is not None:
        user.notify_moves = moves
    if threshold is not None:
        user.notify_threshold = threshold
    return user


def _as_uuid(value: uuid.UUID | str) -> uuid.UUID:
    return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))
