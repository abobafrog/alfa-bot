"""Единое форматирование портфеля в текст для Telegram (HTML).

Используется и ботом (/portfolio), и воркером (показ списка сразу после входа),
поэтому живёт в shared и НЕ зависит от aiogram."""
from __future__ import annotations

from .premium_emoji import pe


def money(x: float) -> str:
    """Сумма с копейками по-русски: 1 013,50 (пробел — тысячи, запятая — копейки)."""
    return f"{x:,.2f}".replace(",", " ").replace(".", ",")


def format_portfolio(s: dict) -> str:
    """s: {total_value, currency, profit_loss, positions[], captured_at?}."""
    cur = "₽" if s.get("currency") == "RUB" else (s.get("currency") or "")
    pl = s.get("profit_loss", 0) or 0
    pl_sign = "⬆️ +" if pl >= 0 else "⬇️ "
    lines = [
        f"📊 <b>Портфель:</b> {money(s['total_value'])} {cur}",
        f"Прибыль/убыток: {pl_sign}{money(pl)} {cur}",
        "",
        "<b>Позиции:</b>",
    ]
    for p in sorted(s["positions"], key=lambda x: x.get("value", 0), reverse=True):
        chg = p.get("day_change_pct", 0) or 0
        arrow = "⬆️" if chg >= 0 else "⬇️"
        qty = p.get("quantity")
        qty_str = f" ×{qty:g}" if qty else ""
        lines.append(
            f"{arrow} {p['ticker']}{qty_str} — {money(p['value'])} {cur} ({chg:+.1f}%)")

    # риск концентрации по сектору
    total = s.get("total_value") or 1
    by_sector: dict[str, float] = {}
    for p in s["positions"]:
        sec = p.get("sector", "Прочее")
        by_sector[sec] = by_sector.get(sec, 0) + (p.get("value") or 0)
    if by_sector:
        top_sector, top_val = max(by_sector.items(), key=lambda kv: kv[1])
        share = top_val / total * 100
        if share > 50:
            lines += ["", f"❗️ Риск: {share:.0f}% активов в секторе «{top_sector}»."]

    if s.get("captured_at"):
        lines += ["", f"<i>Обновлено: {s['captured_at']}</i>"]
    return pe("\n".join(lines))
