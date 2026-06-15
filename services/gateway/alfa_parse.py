"""Парсер портфеля из DOM терминала Альфа-Инвестиции (invest.alfabank.ru).

Текущие позиции терминал получает бинарным WebSocket (position-keeping) и
рисует в гриде. Поэтому читаем не сеть, а отрисованный DOM: строки грида, где
есть колонка `torgPos` (это позиции, а не watchlist). Колонки определяются по
CSS-переменной `--col-<name>-size` в style ячейки.
"""
from __future__ import annotations

import logging

log = logging.getLogger("gateway.alfa_parse")

# JS: собрать строки грида позиций. Берём только строки с ячейкой torgPos
# (watchlist/иные гриды её не имеют). Имя — из SymbolCell, без вложенного рынка.
_READ_ROWS_JS = r"""
() => {
  const rows = [];
  document.querySelectorAll('[role="row"]').forEach(row => {
    const cells = {};
    row.querySelectorAll('[role="cell"]').forEach(c => {
      const m = (c.getAttribute('style') || '').match(/--col-([A-Za-z0-9]+)-size/);
      if (m) cells[m[1]] = (c.innerText || '').trim();
    });
    if (!('torgPos' in cells)) return;            // не позиция
    const nameEl = row.querySelector('[class*="SymbolCell__displayedName"]');
    let name = '';
    if (nameEl) {
      const first = nameEl.childNodes[0];
      name = ((first && first.textContent) || nameEl.textContent || '').trim();
    }
    rows.push({ name, cells });
  });
  return rows;
}
"""


def _num(s) -> float:
    """'1 234,56' / '322,11' / '—' / '' → float."""
    if not s:
        return 0.0
    s = (s.replace("\xa0", "").replace(" ", "").replace("₽", "")
         .replace("%", "").replace(",", ".").strip())
    s = s.replace("−", "-")  # юникод-минус
    try:
        return float(s)
    except ValueError:
        return 0.0


async def _read_rows(page) -> list[dict]:
    try:
        return await page.evaluate(_READ_ROWS_JS)
    except Exception as e:  # noqa: BLE001
        log.warning("чтение грида позиций не удалось: %s", e)
        return []


async def parse_portfolio(responses: list[dict], page) -> dict:
    # дождаться, пока WS прокинет ненулевые стоимости позиций
    rows: list[dict] = []
    for _ in range(20):
        rows = await _read_rows(page)
        if rows and any(_num(r["cells"].get("liquedTorgPosCostRur")) for r in rows):
            break
        await page.wait_for_timeout(1000)

    positions = []
    total = 0.0
    profit_loss = 0.0
    for r in rows:
        c = r["cells"]
        qty = _num(c.get("torgPos"))
        if not qty:
            continue
        price = _num(c.get("price"))
        value = _num(c.get("liquedTorgPosCostRur")) or (qty * price)
        npl = _num(c.get("NPLtoMarketCurPrice"))
        day_pct = _num(c.get("dailyPLPrecenttoMarketCurPrice"))
        name = r.get("name") or "—"
        positions.append({
            "ticker": name,
            "name": name,
            "sector": "Прочее",
            "quantity": qty,
            "value": round(value, 2),
            "day_change_pct": round(day_pct, 2),
        })
        total += value
        profit_loss += npl

    log.info("parse: позиций=%d, стоимость=%.2f", len(positions), total)
    return {
        "portfolio_value": round(total, 2),
        "currency": "RUB",
        "positions": positions,
        "profit_loss": round(profit_loss, 2),
    }
