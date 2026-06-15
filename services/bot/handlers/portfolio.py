"""/portfolio — портфель из кэша; живой фетч — только по кнопке «Обновить»."""
from __future__ import annotations

import asyncio
from datetime import timedelta, timezone

import httpx
from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from shared.config import settings
from shared.crud import get_active_connection, latest_snapshot, save_snapshot
from shared.db import session_scope
from shared.portfolio_format import format_portfolio
from shared.vault import decrypt_session

from ..keyboards import connect_button, portfolio_menu
from ..utils import drop_message

router = Router()

MSK = timezone(timedelta(hours=3))   # московское время (без перехода на летнее)


def _msk(dt) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(MSK).strftime("%d.%m %H:%M")


@router.message(Command("portfolio"))
async def cmd_portfolio(msg: Message) -> None:
    await _show_live(msg, msg.from_user.id)


@router.callback_query(F.data == "menu:portfolio")
async def cb_portfolio(cq: CallbackQuery) -> None:
    await cq.answer("Обновляю…")
    await drop_message(cq)
    await _show_live(cq.message, cq.from_user.id)


@router.callback_query(F.data == "menu:portfolio:refresh")
async def cb_portfolio_refresh(cq: CallbackQuery) -> None:
    await cq.answer("Обновляю…")
    await drop_message(cq)
    await _show_live(cq.message, cq.from_user.id)


async def _show_live(msg: Message, tg_user_id: int) -> None:
    """Живое обновление портфеля при открытии «Мои акции»."""
    loading = await msg.answer("⏳ Обновляю портфель…")
    snap = await asyncio.to_thread(_refresh_and_load, tg_user_id)
    if snap is None:
        await loading.edit_text("У вас нет подключённого счёта. Нажмите кнопку ниже:",
                                reply_markup=connect_button())
        return
    await loading.edit_text(format_portfolio(snap), reply_markup=portfolio_menu())


def _refresh_and_load(tg_user_id: int) -> dict | None:
    """Свежий фетч портфеля по сессии + сохранение снимка. При ошибке — кэш."""
    with session_scope() as db:
        conn = get_active_connection(db, tg_user_id)
        if conn is None:
            return None
        connection_id = conn.id
        try:
            storage_state = decrypt_session(db, connection_id)
        except KeyError:
            storage_state = None

    data = None
    if storage_state is not None:
        try:
            r = httpx.post(f"{settings.gateway_url}/fetch",
                           json={"storage_state": storage_state}, timeout=180)
            r.raise_for_status()
            data = r.json()
        except Exception:  # noqa: BLE001
            data = None

    with session_scope() as db:
        if data and isinstance(data.get("positions"), list):
            save_snapshot(db, connection_id, data)
        snap = latest_snapshot(db, connection_id)
        return _snap_to_dict(snap) if snap else None


def _snap_to_dict(snap) -> dict:
    return {
        "total_value": float(snap.total_value),
        "currency": snap.currency,
        "profit_loss": float(snap.profit_loss),
        "positions": snap.positions,
        "captured_at": _msk(snap.captured_at),
    }
