"""📊 Графики — свечи по популярным акциям и валютам (MOEX) с переключением ◀▶.

Данные: MOEX ISS (бесплатно, без ключа). Рендер: QuickChart (PNG по конфигу).
Переключение между инструментами — редактированием медиа сообщения.
"""
from __future__ import annotations

import asyncio
import json
import urllib.parse
from datetime import date, timedelta

import httpx
from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import (BufferedInputFile, CallbackQuery, InputMediaPhoto,
                           Message)
from aiogram.utils.keyboard import InlineKeyboardBuilder

from ..keyboards import back_menu
from ..utils import drop_message

router = Router()

# (подпись, engine, market, secid на MOEX)
INSTRUMENTS = [
    ("SBER · Сбербанк", "stock", "shares", "SBER"),
    ("GAZP · Газпром", "stock", "shares", "GAZP"),
    ("LKOH · Лукойл", "stock", "shares", "LKOH"),
    ("GMKN · Норникель", "stock", "shares", "GMKN"),
    ("YDEX · Яндекс", "stock", "shares", "YDEX"),
    ("ROSN · Роснефть", "stock", "shares", "ROSN"),
    ("VTBR · ВТБ", "stock", "shares", "VTBR"),
    ("MGNT · Магнит", "stock", "shares", "MGNT"),
    ("MOEX · МосБиржа", "stock", "shares", "MOEX"),
    ("OZON · Озон", "stock", "shares", "OZON"),
    ("💵 USD/RUB", "currency", "selt", "USD000UTSTOM"),
    ("💴 CNY/RUB", "currency", "selt", "CNYRUB_TOM"),  # EUR на MOEX неликвиден
]


def _candles(engine: str, market: str, secid: str) -> list[tuple[str, float]]:
    # за месяц, как в Альфа-Инвестициях: часовые свечи → плавная линия
    frm = (date.today() - timedelta(days=31)).isoformat()
    url = (f"https://iss.moex.com/iss/engines/{engine}/markets/{market}"
           f"/securities/{secid}/candles.json")
    last_exc = None
    for _ in range(3):                       # ретрай: MOEX иногда таймаутит
        try:
            r = httpx.get(url, params={"interval": 60, "from": frm, "iss.meta": "off"},
                          timeout=20)
            d = r.json()["candles"]
            cols, rows = d["columns"], d["data"]
            ci, ti = cols.index("close"), cols.index("begin")
            return [(row[ti], row[ci]) for row in rows if row[ci] is not None]
        except Exception as e:  # noqa: BLE001
            last_exc = e
    if last_exc:
        raise last_exc
    return []


def _render(idx: int) -> tuple[bytes | None, str, float]:
    label, engine, market, secid = INSTRUMENTS[idx % len(INSTRUMENTS)]
    try:
        pts = _candles(engine, market, secid)
    except Exception:  # noqa: BLE001
        return None, label, 0.0
    if not pts:
        return None, label, 0.0
    step = max(1, len(pts) // 60)
    pts = pts[::step]
    labels = [p[0][8:10] + "." + p[0][5:7] for p in pts]  # ДД.ММ
    data = [round(p[1], 2) for p in pts]
    last, first = data[-1], data[0]
    chg = (last - first) / first * 100 if first else 0
    up = chg >= 0
    color = "#1A8E3C" if up else "#EF3124"     # зелёный рост / красный спад
    arrow = "▲" if up else "▼"
    cfg = {
        "type": "line",
        "data": {"labels": labels, "datasets": [{
            "label": label, "data": data, "borderColor": color,
            "backgroundColor": color, "fill": False, "pointRadius": 0,
            "borderWidth": 2, "tension": 0.25}]},
        "options": {
            "plugins": {
                "legend": {"display": False},
                "title": {"display": True, "color": color,
                          "font": {"size": 18, "weight": "bold"},
                          "text": f"{label}   {arrow} {last:g}  ({chg:+.1f}% за месяц)"}},
            "scales": {"x": {"ticks": {"maxTicksLimit": 8}}}},
    }
    c = urllib.parse.quote(json.dumps(cfg, ensure_ascii=False))
    try:
        # v=4 → Chart.js 4 (иначе title/legend из plugins игнорируются)
        r = httpx.get(f"https://quickchart.io/chart?v=4&w=720&h=420&bkg=white&f=png&c={c}",
                      timeout=30)
        if r.status_code == 200 and r.content[:4] == b"\x89PNG":
            return r.content, label, chg
    except Exception:  # noqa: BLE001
        pass
    return None, label, chg


def _nav_kb(idx: int):
    n = len(INSTRUMENTS)
    kb = InlineKeyboardBuilder()
    kb.button(text="◀", callback_data=f"chart:{(idx - 1) % n}")
    kb.button(text=f"{idx + 1}/{n}", callback_data="chart:noop")
    kb.button(text="▶", callback_data=f"chart:{(idx + 1) % n}")
    kb.button(text="🏠 Меню", callback_data="menu:home")
    kb.adjust(3, 1)
    return kb.as_markup()


@router.message(Command("charts"))
async def cmd_charts(msg: Message) -> None:
    await _show(msg, 0, edit=False)


@router.callback_query(F.data == "menu:charts")
async def cb_charts(cq: CallbackQuery) -> None:
    await cq.answer("Загружаю график…")
    await drop_message(cq)
    await _show(cq.message, 0, edit=False)


@router.callback_query(F.data.startswith("chart:"))
async def cb_chart_nav(cq: CallbackQuery) -> None:
    arg = cq.data.split(":", 1)[1]
    if arg == "noop":
        await cq.answer()
        return
    await cq.answer()
    try:
        idx = int(arg)
    except ValueError:
        return
    await _show(cq.message, idx, edit=True)


async def _show(msg: Message, idx: int, edit: bool) -> None:
    png, label, chg = await asyncio.to_thread(_render, idx)
    if png is None:
        text = f"Не удалось загрузить график {label}. Попробуйте позже."
        if edit:
            try:
                await msg.edit_caption(caption=text, reply_markup=_nav_kb(idx))
                return
            except Exception:  # noqa: BLE001
                pass
        await msg.answer(text, reply_markup=back_menu())
        return
    arrow = "📈" if chg >= 0 else "📉"     # рост — зелёная, падение — красная
    caption = f"📊 {label}\n{arrow} {chg:+.1f}% за месяц"
    if edit:
        try:
            await msg.edit_media(
                InputMediaPhoto(media=BufferedInputFile(png, "chart.png"),
                                caption=caption),
                reply_markup=_nav_kb(idx))
            return
        except Exception:  # noqa: BLE001
            pass
    await msg.answer_photo(BufferedInputFile(png, "chart.png"),
                           caption=caption, reply_markup=_nav_kb(idx))
