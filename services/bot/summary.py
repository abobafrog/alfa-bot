"""Сводка портфеля для главного меню: вложено → сейчас (рост с учётом цен)."""
from __future__ import annotations

from datetime import timedelta, timezone

from shared.crud import get_active_connection, latest_snapshot
from shared.db import session_scope
from shared.portfolio_format import money
from shared.premium_emoji import pe

_MSK = timezone(timedelta(hours=3))


def portfolio_summary(tg_user_id: int) -> str | None:
    """Старт (вложено = текущая стоимость − прибыль/убыток) → сейчас + изменение.
    Данные кэшированные (на момент последнего снимка). None, если счёта нет."""
    with session_scope() as db:
        conn = get_active_connection(db, tg_user_id)
        if conn is None:
            return None
        snap = latest_snapshot(db, conn.id)
        if snap is None:
            return None
        now = float(snap.total_value)
        pl = float(snap.profit_loss)
        cur = "₽" if snap.currency == "RUB" else snap.currency
        ts = snap.captured_at

    when = ts.replace(tzinfo=timezone.utc).astimezone(_MSK).strftime("%d.%m %H:%M") \
        if ts.tzinfo is None else ts.astimezone(_MSK).strftime("%d.%m %H:%M")
    start = now - pl  # себестоимость: сколько вложено в бумаги изначально
    pct = (pl / start * 100) if start else 0.0
    sign = "⬆️ +" if pl >= 0 else "⬇️ "
    return pe(
        f"💼 <b>История портфеля</b>\n"
        f"Старт (вложено): {money(start)} {cur}\n"
        f"Сейчас: {money(now)} {cur}\n"
        f"Изменение: {sign}{money(pl)} {cur} ({pct:+.2f}%)\n"
        f"<i>* данные на {when}. Обновить — открой «Мои акции».</i>"
    )
