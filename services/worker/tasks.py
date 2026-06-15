"""Celery-задачи worker'а (ТОНКИЙ координатор: без Playwright и без X11).

Браузерную работу делает browser-gateway по HTTP. Worker:
  • инициирует live-view сессию,
  • шлёт пользователю ссылку на окно входа,
  • дожидается успешной авторизации,
  • забирает storage_state и ШИФРУЕТ его (Vault),
  • инициирует уничтожение live-view сессии.
"""
from __future__ import annotations

import logging
import time

from celery.schedules import crontab
from sqlalchemy import select

from shared.config import settings
from shared.crud import (get_connection, latest_snapshot, record_alert,
                         save_snapshot, set_connection_status)
from shared.db import session_scope
from shared.models import Connection
from shared.portfolio_format import format_portfolio
from shared.queue import celery_app
from shared.vault import decrypt_session, encrypt_session

from . import gateway_client as gw
from .connectors import CONNECTORS
from .notify import delete_message, notify_user

log = logging.getLogger("tasks")


# ─────────────────────────── connect ───────────────────────────
@celery_app.task(name="worker.tasks.connect_account")
def connect_account(connection_id: str) -> None:
    with session_scope() as db:
        conn = get_connection(db, connection_id)
        if conn is None:
            return
        tg_user_id = conn.user.tg_user_id
        set_connection_status(db, connection_id, "running")

    # MOCK-режим: без gateway, эмулируем сессию
    if settings.mock_login:
        _persist_session(connection_id, tg_user_id,
                         {"cookies": [{"name": "demo_session",
                                       "value": f"mock-{connection_id}"}],
                          "origins": []})
        return

    # 1) поднять live-view сессию в gateway
    try:
        sess = gw.create_session(connection_id)
    except gw.NoFreeSlot:
        _fail(connection_id, tg_user_id, "no_free_slot",
              "⏳ Сейчас все окна входа заняты. Попробуйте /connect через пару минут.")
        return
    except Exception as e:  # noqa: BLE001
        log.exception("gateway create failed")
        _fail(connection_id, tg_user_id, str(e)[:200],
              "⚠️ Не удалось открыть окно входа. Попробуйте позже.")
        return

    session_id = sess["session_id"]
    live_view_url = sess["live_view_url"]

    # 2) отдать пользователю ссылку на окно входа
    with session_scope() as db:
        c = get_connection(db, connection_id)
        if c:
            c.live_view_url = live_view_url
    mins = settings.auth_timeout_seconds // 60
    link_msg_id = notify_user(
        tg_user_id,
        "🖥 <b>Окно входа открыто.</b> Войдите в Альфа-Инвестиции самостоятельно "
        "(логин, пароль, 2FA) по ссылке — мы не видим и не сохраняем эти данные.\n\n"
        f"{live_view_url}\n\n⏳ У вас {mins} мин.",
    )

    # 3) ждать авторизации (poll gateway)
    waited, step = 0, 2
    while waited < settings.auth_timeout_seconds:
        try:
            status = gw.get_status(session_id)
        except Exception:  # noqa: BLE001
            status = "pending"
        if status == "logged_in":
            break
        if status in ("expired", "gone"):
            delete_message(tg_user_id, link_msg_id)
            _fail(connection_id, tg_user_id, status,
                  "⏳ Время входа истекло. Попробуйте /connect снова.")
            gw.destroy(session_id)
            return
        time.sleep(step)
        waited += step
    else:
        delete_message(tg_user_id, link_msg_id)
        _fail(connection_id, tg_user_id, "auth_timeout",
              "⏳ Время входа истекло. Попробуйте /connect снова.")
        gw.destroy(session_id)
        return

    # вход выполнен — ссылка больше не нужна, убираем её
    delete_message(tg_user_id, link_msg_id)

    # 4) забрать storage_state (gateway уничтожает live-view сессию)
    try:
        storage_state = gw.finalize(session_id)
    except Exception as e:  # noqa: BLE001
        log.exception("finalize failed")
        _fail(connection_id, tg_user_id, str(e)[:200],
              "⚠️ Не удалось сохранить сессию. Попробуйте /connect снова.")
        gw.destroy(session_id)
        return

    # 5) зашифровать и сохранить
    _persist_session(connection_id, tg_user_id, storage_state)


def _persist_session(connection_id: str, tg_user_id: int, storage_state: dict) -> None:
    with session_scope() as db:
        encrypt_session(db, connection_id, storage_state)
        set_connection_status(db, connection_id, "active", connected=True)
    if isinstance(storage_state, dict):
        storage_state.clear()
    _do_refresh(connection_id)

    # сразу показать пользователю список акций (окно входа к этому моменту закрыто)
    with session_scope() as db:
        snap = latest_snapshot(db, connection_id)
        body = format_portfolio({
            "total_value": float(snap.total_value),
            "currency": snap.currency,
            "profit_loss": float(snap.profit_loss),
            "positions": snap.positions,
        }) if snap else None
    head = ("✅ <b>Счёт Альфа-Инвестиции подключён!</b>\n"
            "Сессия зашифрована (AES-256-GCM).\n\n")
    notify_user(tg_user_id,
                head + body if body else head + "Откройте /portfolio.")
    # автоматически показать главное меню
    notify_user(tg_user_id, "🏠 <b>Главное меню</b>", reply_markup=_MAIN_MENU_KB)


# Главное меню (для подключённого счёта) в формате Telegram inline keyboard.
# Дублирует services/bot/keyboards.main_menu(connected=True), т.к. worker без aiogram.
_MAIN_MENU_KB = {"inline_keyboard": [
    [{"text": "📈 Мои акции", "callback_data": "menu:portfolio"},
     {"text": "🔥 Топы", "callback_data": "menu:tops"}],
    [{"text": "💡 Советы", "callback_data": "menu:advice"},
     {"text": "📊 Графики", "callback_data": "menu:charts"}],
    [{"text": "📜 История", "callback_data": "menu:history"},
     {"text": "👤 Профиль", "callback_data": "menu:settings"}],
    [{"text": "🔔 Уведомления", "callback_data": "menu:alerts"},
     {"text": "🚪 Выйти", "callback_data": "connect:disconnect"}],
]}


def _fail(connection_id: str, tg_user_id: int, error: str, user_msg: str) -> None:
    with session_scope() as db:
        set_connection_status(db, connection_id, "failed", error=error)
    notify_user(tg_user_id, user_msg)


# ─────────────────────────── refresh ───────────────────────────
@celery_app.task(name="worker.tasks.refresh_portfolio")
def refresh_portfolio(connection_id: str) -> None:
    _do_refresh(connection_id)


def _do_refresh(connection_id: str) -> None:
    with session_scope() as db:
        conn = get_connection(db, connection_id)
        if conn is None or conn.status != "active":
            return
        connector = CONNECTORS.get(conn.connector)
        if connector is None:
            return
        try:
            storage_state = decrypt_session(db, connection_id)
        except KeyError:
            return
        # предыдущий снимок — чтобы сравнить и уведомить об изменениях
        prev = latest_snapshot(db, connection_id)
        prev_by_ticker = {p["ticker"]: p for p in (prev.positions if prev else [])}
        tg_user_id = conn.user.tg_user_id
        user_id = conn.user_id
        # настройки уведомлений пользователя
        notify_moves = bool(conn.user.notify_moves)
        threshold = float(conn.user.notify_threshold)

        data = connector.fetch_portfolio(storage_state)
        if isinstance(storage_state, dict):
            storage_state.clear()
        save_snapshot(db, connection_id, data)

        if prev is not None and notify_moves:
            _notify_changes(db, user_id, tg_user_id, prev_by_ticker, data, threshold)


def _price(pos: dict) -> float:
    """Цена за акцию: value/quantity (если есть количество), иначе value."""
    qty = pos.get("quantity") or 0
    value = pos.get("value") or 0
    return value / qty if qty else value


def _notify_changes(db, user_id: int, tg_user_id: int,
                    prev_by_ticker: dict, data: dict,
                    threshold: float | None = None) -> None:
    """Сравнить новые позиции с предыдущими и уведомить о значимых движениях."""
    if threshold is None:
        threshold = settings.alert_change_pct
    risers: list[tuple[dict, float]] = []
    fallers: list[tuple[dict, float]] = []
    for p in data["positions"]:
        prev = prev_by_ticker.get(p["ticker"])
        if not prev:
            continue
        old, new = _price(prev), _price(p)
        if old <= 0 or new <= 0:
            continue
        chg = (new - old) / old * 100
        if abs(chg) >= threshold:
            (risers if chg > 0 else fallers).append((p, chg))

    if not risers and not fallers:
        return

    cur = "₽" if data["currency"] == "RUB" else data["currency"]

    def _line(p: dict, chg: float, arrow: str) -> str:
        name = p.get("name", "")
        return (f"{arrow} <b>{p['ticker']}</b> {name}: {chg:+.1f}% → "
                f"{p['value']:,.0f} {cur}").replace(",", " ")

    lines = ["🔔 <b>Изменения в портфеле</b>", ""]
    lines += [_line(p, c, "📈") for p, c in sorted(risers, key=lambda x: -x[1])]
    lines += [_line(p, c, "📉") for p, c in sorted(fallers, key=lambda x: x[1])]

    record_alert(db, user_id, "price_move", {
        "risers": [{"ticker": p["ticker"], "pct": round(c, 2)} for p, c in risers],
        "fallers": [{"ticker": p["ticker"], "pct": round(c, 2)} for p, c in fallers],
    })
    notify_user(tg_user_id, "\n".join(lines))


@celery_app.task(name="worker.tasks.refresh_all")
def refresh_all() -> None:
    with session_scope() as db:
        ids = db.scalars(
            select(Connection.id).where(Connection.status == "active")).all()
    for cid in ids:
        _do_refresh(str(cid))


celery_app.conf.beat_schedule = {
    # Реже, чтобы не дёргать счёт Альфы лишний раз (раз в 4 часа).
    "refresh-all-4h": {
        "task": "worker.tasks.refresh_all",
        "schedule": crontab(minute=0, hour="*/4"),
    },
}
