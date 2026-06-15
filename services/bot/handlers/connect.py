"""/start, /connect, /disconnect — управление подключением счёта."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from shared.config import settings
from shared.crud import (create_connection, get_active_connection,
                         get_open_connection, set_connection_status, upsert_user)
from shared.db import session_scope
from shared.premium_emoji import pe
from shared.queue import celery_app
from shared.vault import delete_session

from ..keyboards import main_menu
from ..summary import portfolio_summary
from ..utils import drop_message

router = Router()


@router.message(Command("start"))
async def cmd_start(msg: Message) -> None:
    connected = await asyncio.to_thread(
        _upsert_status, msg.from_user.id, msg.from_user.username)
    text = (
        "👋 <b>AI Portfolio Monitor</b>\n\n"
        "Слежу за вашим портфелем в Альфа-Инвестициях.\n\n"
        "⚠️ Я <b>не храню</b> логин, пароль и коды — только зашифрованную "
        "сессию браузера. Вы входите сами."
    )
    if connected:
        summary = await asyncio.to_thread(portfolio_summary, msg.from_user.id)
        if summary:
            text += "\n\n" + summary
    text += "\n\nВыберите действие 👇"
    await msg.answer(text, reply_markup=main_menu(connected))


@router.message(Command("connect"))
async def cmd_connect(msg: Message) -> None:
    await _start_connect(msg, msg.from_user.id, msg.from_user.username)


@router.callback_query(F.data == "connect:start")
async def cb_connect(cq: CallbackQuery) -> None:
    await drop_message(cq)
    await _start_connect(cq.message, cq.from_user.id, cq.from_user.username)
    await cq.answer()


async def _start_connect(msg: Message, tg_user_id: int, username: str | None) -> None:
    state, connection_id, live_view_url = await asyncio.to_thread(
        _begin_connection, tg_user_id, username)

    # Правило «один пользователь — один счёт».
    if state == "active":
        await msg.answer(pe(
            "✅ У вас уже подключён счёт Альфа-Инвестиции.\n"
            "Откройте /portfolio, или /disconnect — чтобы отвязать и подключить заново."),
            reply_markup=main_menu(connected=True))
        return
    if state == "in_progress":
        text = ["🔐 <b>Подключение уже запущено</b> — завершите вход."]
        if live_view_url:
            text.append(f"\n🖥 Окно входа: {live_view_url}")
        text.append("\nИли /disconnect, чтобы начать заново.")
        await msg.answer("\n".join(text))
        return

    # state == "new" — ставим задачу Browser Worker'у
    celery_app.send_task("worker.tasks.connect_account", args=[connection_id])

    text = [
        "🔐 <b>Подключение Альфа-Инвестиции</b>",
        "",
        "Открываю защищённую браузерную сессию. Войдите <b>самостоятельно</b> "
        "(логин, пароль, 2FA) — я не вижу и не сохраняю эти данные.",
    ]
    if live_view_url:
        text.append(f"\n🖥 Окно входа: {live_view_url}")
    elif settings.mock_login:
        text.append("\n<i>DEMO-режим: вход эмулируется автоматически.</i>")
    text.append("\nКак только вход завершится — пришлю подтверждение.")
    await msg.answer("\n".join(text))


@router.message(Command("disconnect"))
async def cmd_disconnect(msg: Message) -> None:
    await _disconnect(msg, msg.from_user.id)


@router.callback_query(F.data == "connect:disconnect")
async def cb_disconnect(cq: CallbackQuery) -> None:
    await drop_message(cq)
    await _disconnect(cq.message, cq.from_user.id)
    await cq.answer()


async def _disconnect(msg: Message, tg_user_id: int) -> None:
    ok = await asyncio.to_thread(_revoke, tg_user_id)
    if ok:
        await msg.answer(pe("✅ Счёт отключён, зашифрованная сессия удалена."),
                         reply_markup=main_menu(connected=False))
    else:
        await msg.answer("У вас нет активного подключения.",
                         reply_markup=main_menu(connected=False))


# ─── синхронные операции с БД (выполняются в thread-pool) ───
def _upsert_status(tg_user_id: int, username: str | None) -> bool:
    """Upsert пользователя; → есть ли активное подключение."""
    with session_scope() as db:
        upsert_user(db, tg_user_id, username)
        return get_active_connection(db, tg_user_id) is not None


def _begin_connection(tg_user_id: int,
                      username: str | None) -> tuple[str, str, str | None]:
    """→ (state, connection_id, live_view_url). state: active | in_progress | new."""
    with session_scope() as db:
        user = upsert_user(db, tg_user_id, username)
        existing = get_open_connection(db, tg_user_id)
        if existing is not None:
            if existing.status == "active":
                return "active", str(existing.id), existing.live_view_url
            # pending/running: ещё актуально или протухло?
            age = (datetime.now(timezone.utc) - existing.created_at).total_seconds()
            if age < settings.auth_timeout_seconds:
                return "in_progress", str(existing.id), existing.live_view_url
            set_connection_status(db, existing.id, "expired")  # протухло — закрываем
        conn = create_connection(db, user.id, connector="alfa")
        return "new", str(conn.id), conn.live_view_url


def _revoke(tg_user_id: int) -> bool:
    with session_scope() as db:
        conn = get_active_connection(db, tg_user_id)
        if conn is None:
            return False
        delete_session(db, conn.id)
        set_connection_status(db, conn.id, "revoked")
        return True
