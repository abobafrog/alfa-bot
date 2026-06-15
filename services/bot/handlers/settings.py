"""/settings и /help — профиль, тариф, помощь, топы."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import httpx
from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from shared.config import settings
from shared.crud import (get_active_connection, get_user, latest_snapshot,
                         update_notify, upsert_user)
from shared.db import session_scope
from shared.portfolio_format import money
from shared.premium_emoji import pe
from shared.vault import decrypt_session

from ..ai import analyze_trends, generate_advice
from ..keyboards import alerts_menu, back_menu, connect_button, main_menu
from ..summary import portfolio_summary
from ..utils import drop_message

router = Router()


@router.message(Command("help"))
async def cmd_help(msg: Message) -> None:
    await msg.answer(
        "<b>Команды</b>\n"
        "/start — начать\n"
        "/connect — подключить счёт Альфа\n"
        "/portfolio — мои акции и метрики\n"
        "/tops — топы (что в тренде)\n"
        "/advice — ИИ-советы по портфелю\n"
        "/disconnect — отключить счёт\n"
        "/settings — профиль и тариф\n"
        "/help — помощь\n\n"
        "ℹ️ Бот даёт аналитику, а не инвестиционные рекомендации."
    )


@router.message(Command("settings"))
async def cmd_settings(msg: Message) -> None:
    await _show(msg, msg.from_user.id, msg.from_user.username)


@router.callback_query(F.data == "menu:settings")
async def cb_settings(cq: CallbackQuery) -> None:
    await drop_message(cq)
    await _show(cq.message, cq.from_user.id, cq.from_user.username)
    await cq.answer()


@router.callback_query(F.data == "menu:home")
async def cb_home(cq: CallbackQuery) -> None:
    await drop_message(cq)
    text, connected = await asyncio.to_thread(_home_text, cq.from_user.id)
    await cq.message.answer(text, reply_markup=main_menu(connected))
    await cq.answer()


def _home_text(tg_user_id: int) -> tuple[str, bool]:
    """Текст главного меню + статус подключения (с историей портфеля)."""
    connected = _connected(tg_user_id)
    text = "🏠 <b>Главное меню</b>"
    if connected:
        summary = portfolio_summary(tg_user_id)
        if summary:
            text += "\n\n" + summary
    return text, connected


@router.message(Command("tops"))
async def cmd_tops(msg: Message) -> None:
    await _show_tops(msg, msg.from_user.id)


@router.callback_query(F.data == "menu:tops")
async def cb_tops(cq: CallbackQuery) -> None:
    await cq.answer("Загружаю топы…")
    await drop_message(cq)
    await _show_tops(cq.message, cq.from_user.id)


async def _show_tops(msg: Message, tg_user_id: int) -> None:
    loading = await msg.answer("🔥 Загружаю топы и анализирую…")
    state, text = await asyncio.to_thread(_build_tops, tg_user_id)
    if state == "no_account":
        await loading.edit_text("Сначала подключите счёт Альфа-Инвестиции:",
                                reply_markup=connect_button())
        return
    if state == "error":
        await loading.edit_text("Не удалось получить топы — попробуйте позже.",
                                reply_markup=back_menu())
        return
    await loading.edit_text(pe(text), reply_markup=back_menu())


def _build_tops(tg_user_id: int) -> tuple[str, str | None]:
    """→ (state, text). state: no_account | error | ok. Тренды + ИИ-разбор."""
    with session_scope() as db:
        conn = get_active_connection(db, tg_user_id)
        if conn is None:
            return "no_account", None
        try:
            ss = decrypt_session(db, conn.id)
        except KeyError:
            return "no_account", None
    try:
        r = httpx.post(f"{settings.gateway_url}/trends",
                       json={"storage_state": ss}, timeout=90)
        r.raise_for_status()
        trends = r.json().get("trends", [])
    except Exception:  # noqa: BLE001
        trends = []
    if not trends:
        return "error", None

    lines = ["⭐️ <b>В тренде сегодня</b>", ""]
    for i, t in enumerate(trends, 1):
        lines.append(f"{i}. <b>{t['ticker']}</b> — {t['name']}")

    ai = analyze_trends(trends)
    if ai:
        lines += ["", "🤖 <b>Разбор</b>", ai]
    elif ai is None:
        lines += ["", "<i>ИИ-разбор: задайте OPENROUTER_API_KEY в .env.</i>"]
    else:
        lines += ["", "<i>ИИ-разбор сейчас недоступен (модели заняты).</i>"]
    return "ok", "\n".join(lines)


@router.message(Command("advice"))
async def cmd_advice(msg: Message) -> None:
    await _show_advice(msg, msg.from_user.id)


@router.callback_query(F.data == "menu:advice")
async def cb_advice(cq: CallbackQuery) -> None:
    await cq.answer("Анализирую…")
    await drop_message(cq)
    await _show_advice(cq.message, cq.from_user.id)


async def _show_advice(msg: Message, tg_user_id: int) -> None:
    loading = await msg.answer("💡 Анализирую портфель…")
    state, advice = await asyncio.to_thread(_build_advice, tg_user_id)
    if state == "no_account":
        await loading.edit_text("Сначала подключите счёт Альфа-Инвестиции:",
                                reply_markup=connect_button())
    elif state == "no_key":
        await loading.edit_text(
            "🤖 ИИ-советы не настроены: задайте <code>OPENROUTER_API_KEY</code> в .env.",
            reply_markup=back_menu())
    elif state == "error":
        await loading.edit_text("Не удалось сгенерировать совет — попробуйте позже.",
                                reply_markup=back_menu())
    else:
        await loading.edit_text(pe("⚡️ <b>Советы по портфелю</b>\n\n" + advice),
                                reply_markup=back_menu())


def _build_advice(tg_user_id: int) -> tuple[str, str | None]:
    """→ (state, advice). state: no_account | no_key | error | ok.

    Анализирует трендовые акции (варианты) с учётом текущего портфеля.
    """
    with session_scope() as db:
        conn = get_active_connection(db, tg_user_id)
        if conn is None:
            return "no_account", None
        try:
            ss = decrypt_session(db, conn.id)
        except KeyError:
            return "no_account", None
        snap = latest_snapshot(db, conn.id)
        portfolio = {
            "total_value": float(snap.total_value),
            "currency": snap.currency,
            "positions": snap.positions,
        } if snap else None

    # варианты для анализа = трендовые акции из gateway
    try:
        r = httpx.post(f"{settings.gateway_url}/trends",
                       json={"storage_state": ss}, timeout=90)
        r.raise_for_status()
        candidates = r.json().get("trends", [])
    except Exception:  # noqa: BLE001
        candidates = []

    advice = generate_advice(candidates, portfolio)
    if advice is None:
        return "no_key", None
    if not advice:
        return "error", None
    return "ok", advice


@router.message(Command("history"))
async def cmd_history(msg: Message) -> None:
    await _show_history(msg, msg.from_user.id)


@router.callback_query(F.data == "menu:history")
async def cb_history(cq: CallbackQuery) -> None:
    await cq.answer("История…")
    await drop_message(cq)
    await _show_history(cq.message, cq.from_user.id)


async def _show_history(msg: Message, tg_user_id: int) -> None:
    loading = await msg.answer("📜 Загружаю историю операций…")
    state, text = await asyncio.to_thread(_build_history, tg_user_id)
    if state == "no_account":
        await loading.edit_text("Сначала подключите счёт Альфа-Инвестиции:",
                                reply_markup=connect_button())
    elif state == "empty":
        await loading.edit_text("📜 Операций пока нет.", reply_markup=back_menu())
    elif state == "error":
        await loading.edit_text("Не удалось загрузить историю — попробуйте позже.",
                                reply_markup=back_menu())
    else:
        await loading.edit_text(pe(text), reply_markup=back_menu())


_MSK = timezone(timedelta(hours=3))


def _op_date(s: str | None) -> str:
    if not s:
        return ""
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt.astimezone(_MSK).strftime("%d.%m.%Y %H:%M")
    except Exception:  # noqa: BLE001
        return (s or "")[:16]


def _fmt_op(op: dict) -> str:
    d = _op_date(op.get("date"))
    sym = op.get("symbolObject") or op.get("name") or "—"
    total = (op.get("totalValue") or {}).get("amount")
    price = (op.get("instrumentValue") or {}).get("amount")
    qty = op.get("instrumentsQuantity")
    typ = op.get("type")
    if typ == "E":  # биржевая сделка
        buy = (op.get("direction", 1) or 1) >= 0
        tag = "⬆️ Покупка" if buy else "⬇️ Продажа"
        body = f"{tag} {sym}"
        if qty:
            body += f" ×{qty:g}"
        if price:
            body += f" по {money(price)}"
        if total:
            body += f" = {money(total)} ₽"
        return f"{d} — {body}"
    if typ == "D":  # дивиденды/купоны
        return (f"{d} — 💰 Доход {sym}: {money(total)} ₽" if total
                else f"{d} — 💰 Доход {sym}")
    return f"{d} — {sym}: {money(total)} ₽" if total else f"{d} — {sym}"


def _build_history(tg_user_id: int) -> tuple[str, str | None]:
    """→ (state, text). state: no_account | empty | error | ok."""
    with session_scope() as db:
        conn = get_active_connection(db, tg_user_id)
        if conn is None:
            return "no_account", None
        try:
            ss = decrypt_session(db, conn.id)
        except KeyError:
            return "no_account", None
    try:
        r = httpx.post(f"{settings.gateway_url}/operations",
                       json={"storage_state": ss}, timeout=120)
        r.raise_for_status()
        ops = r.json().get("operations", [])
    except Exception:  # noqa: BLE001
        return "error", None
    if not ops:
        return "empty", None
    lines = ["📜 <b>История операций</b>", ""]
    for op in ops[:15]:
        lines.append(_fmt_op(op))
    return "ok", "\n".join(lines)


@router.message(Command("alerts"))
async def cmd_alerts(msg: Message) -> None:
    text, moves, thr = await asyncio.to_thread(_alerts_state, msg.from_user.id,
                                               msg.from_user.username)
    await msg.answer(text, reply_markup=alerts_menu(moves, thr))


@router.callback_query(F.data == "menu:alerts")
async def cb_alerts(cq: CallbackQuery) -> None:
    await drop_message(cq)
    text, moves, thr = await asyncio.to_thread(_alerts_state, cq.from_user.id,
                                               cq.from_user.username)
    await cq.message.answer(text, reply_markup=alerts_menu(moves, thr))
    await cq.answer()


@router.callback_query(F.data == "notif:moves")
async def cb_notif_moves(cq: CallbackQuery) -> None:
    await asyncio.to_thread(_toggle_moves, cq.from_user.id)
    text, moves, thr = await asyncio.to_thread(_alerts_state, cq.from_user.id,
                                               cq.from_user.username)
    await cq.message.edit_text(text, reply_markup=alerts_menu(moves, thr))
    await cq.answer("Сохранено")


@router.callback_query(F.data.startswith("notif:thr:"))
async def cb_notif_thr(cq: CallbackQuery) -> None:
    try:
        thr_val = float(cq.data.rsplit(":", 1)[1])
    except ValueError:
        await cq.answer()
        return
    await asyncio.to_thread(_set_threshold, cq.from_user.id, thr_val)
    text, moves, thr = await asyncio.to_thread(_alerts_state, cq.from_user.id,
                                               cq.from_user.username)
    await cq.message.edit_text(text, reply_markup=alerts_menu(moves, thr))
    await cq.answer("Сохранено")


def _alerts_state(tg_user_id: int, username: str | None) -> tuple[str, bool, float]:
    with session_scope() as db:
        user = upsert_user(db, tg_user_id, username)
        moves = bool(user.notify_moves)
        thr = float(user.notify_threshold)
    status = "включены ✅" if moves else "выключены ❌"
    text = (
        "🔔 <b>Уведомления</b>\n\n"
        f"Рост/падение акций: <b>{status}</b>\n"
        f"Порог срабатывания: <b>{thr:g}%</b>\n"
        "Проверка: при обновлении портфеля (раз в 4 часа и по кнопке «Обновить»).\n\n"
        "Настройте ниже 👇"
    )
    return pe(text), moves, thr


def _toggle_moves(tg_user_id: int) -> None:
    with session_scope() as db:
        user = get_user(db, tg_user_id)
        if user is not None:
            update_notify(db, tg_user_id, moves=not bool(user.notify_moves))


def _set_threshold(tg_user_id: int, value: float) -> None:
    with session_scope() as db:
        update_notify(db, tg_user_id, threshold=value)


async def _show(msg: Message, tg_user_id: int, username: str | None) -> None:
    loading = await msg.answer("👤 Загружаю профиль…")
    info = await asyncio.to_thread(_load, tg_user_id, username)
    status = "✅ подключён" if info["has_account"] else "— не подключён"
    lines = ["👤 <b>Профиль</b>"]
    if info.get("full_name"):
        lines.append(f"Имя: <b>{info['full_name']}</b>")
    if info.get("login"):
        lines.append(f"Логин Альфа: <b>{info['login']}</b>")
    lines.append(f"Счёт Альфа: {status}")
    await loading.edit_text(pe("\n".join(lines)), reply_markup=back_menu())


def _load(tg_user_id: int, username: str | None) -> dict:
    with session_scope() as db:
        upsert_user(db, tg_user_id, username)
        conn = get_active_connection(db, tg_user_id)
        has_account = conn is not None
        ss = None
        if conn is not None:
            try:
                ss = decrypt_session(db, conn.id)
            except KeyError:
                ss = None

    full_name = login = None
    if ss is not None:
        try:
            r = httpx.post(f"{settings.gateway_url}/userinfo",
                           json={"storage_state": ss}, timeout=60)
            r.raise_for_status()
            d = r.json()
            full_name = d.get("full_name")
            login = d.get("login")
        except Exception:  # noqa: BLE001
            pass
    return {"has_account": has_account, "full_name": full_name, "login": login}


def _connected(tg_user_id: int) -> bool:
    with session_scope() as db:
        return get_active_connection(db, tg_user_id) is not None


# Фоллбэк: любое необработанное сообщение → показать меню (не «не поняла»).
# Должен быть ПОСЛЕДНИМ хендлером (роутер settings подключается последним).
@router.message()
async def fallback(msg: Message) -> None:
    connected = await asyncio.to_thread(_connected, msg.from_user.id)
    await msg.answer("👇 Воспользуйтесь меню:", reply_markup=main_menu(connected))
