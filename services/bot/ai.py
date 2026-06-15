"""ИИ через OpenRouter (OpenAI-совместимый API, бесплатные модели).

generate_advice — что из трендов перспективнее с учётом портфеля.
analyze_trends — короткий разбор трендовых акций (для «Топов»).
Образовательный анализ, НЕ инвестиционная рекомендация.
"""
from __future__ import annotations

import html as _html
import logging
import re

import httpx

from shared.config import settings

log = logging.getLogger("ai")


def _md_to_html(s: str) -> str:
    """Markdown от модели → безопасный Telegram-HTML (b/i/code, без таблиц)."""
    if not s:
        return s
    out = []
    for line in s.split("\n"):
        st = line.strip()
        if st and set(st) <= set("|-: "):       # строка-разделитель таблицы
            continue
        if st.count("|") >= 2:                   # строка таблицы → через « — »
            cells = [c.strip() for c in st.strip("|").split("|")]
            line = " — ".join(c for c in cells if c)
        out.append(line)
    s = "\n".join(out)
    s = _html.escape(s, quote=False)             # экранируем & < > до вставки тегов
    s = re.sub(r"(?m)^\s{0,3}#{1,6}\s*(.+?)\s*#*\s*$", r"<b>\1</b>", s)  # заголовки
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
    s = re.sub(r"__(.+?)__", r"<b>\1</b>", s)
    s = re.sub(r"(?<!\*)\*(?!\s)(.+?)(?<!\s)\*(?!\*)", r"<i>\1</i>", s)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    s = re.sub(r"(?m)^\s*[\*\-]\s+", "• ", s)    # маркеры списка
    return s.strip()

_URL = "https://openrouter.ai/api/v1/chat/completions"

# Запасные бесплатные модели — пробуем по очереди, если основная занята (429).
_FALLBACKS = [
    "openai/gpt-oss-120b:free",
    "nvidia/nemotron-3-super-120b-a12b:free",
    "google/gemma-4-26b-a4b-it:free",
    "openai/gpt-oss-20b:free",
    "meta-llama/llama-3.3-70b-instruct:free",
]

_DISCLAIMER = "<i>Это не индивидуальная инвестиционная рекомендация.</i>"
# Общее требование к формату — без markdown-разметки и таблиц.
_FORMAT = (" Пиши обычным текстом или простым списком с « - ». "
           "НЕ используй markdown (**, ##, таблицы с |) и не пиши дисклеймер сам.")

_SYS_ADVICE = (
    "Ты — ассистент-аналитик по инвестициям в Telegram-боте. Тебе дают список "
    "трендовых акций (варианты) и, возможно, текущий портфель пользователя. "
    "Кратко разбери, какие из ПРЕДСТАВЛЕННЫХ акций выглядят перспективнее и почему "
    "(сектор, диверсификация портфеля, на что обратить внимание). Сделай короткий "
    "топ-3 из списка. По-русски, до ~12 строк, дружелюбно, без обещаний доходности."
    + _FORMAT
)

_SYS_TRENDS = (
    "Ты — аналитик по акциям в Telegram-боте. Тебе дают список трендовых акций. "
    "Дай очень краткий разбор: по одной строке на бумагу — что за компания/сектор "
    "и почему может быть в тренде. По-русски, без обещаний доходности." + _FORMAT
)


def _complete(system: str, user: str) -> str | None:
    """Запрос к OpenRouter с перебором моделей. → текст; '' ошибка; None нет ключа."""
    if not settings.openrouter_api_key:
        return None
    headers = {
        "Authorization": f"Bearer {settings.openrouter_api_key}",
        "HTTP-Referer": "https://github.com/ai-portfolio-monitor",
        "X-Title": "AI Portfolio Monitor",
    }
    messages = [{"role": "system", "content": system},
                {"role": "user", "content": user}]
    models = [settings.openrouter_model] + [
        m for m in _FALLBACKS if m != settings.openrouter_model]
    last = ""
    for model in models:
        try:
            r = httpx.post(_URL, headers=headers, timeout=90, json={
                "model": model, "max_tokens": 1000, "messages": messages})
            if r.status_code == 200:
                txt = r.json()["choices"][0]["message"]["content"].strip()
                if txt:
                    return _md_to_html(txt) + "\n\n" + _DISCLAIMER
            else:
                last = f"{model}: {r.status_code}"
                log.warning("openrouter %s → %s", model, r.status_code)
        except Exception as e:  # noqa: BLE001
            last = f"{model}: {e}"
            log.warning("openrouter %s exc: %s", model, e)
    log.warning("openrouter: все модели не сработали (%s)", last)
    return ""


def generate_advice(candidates: list[dict],
                    portfolio: dict | None = None) -> str | None:
    if not settings.openrouter_api_key:
        return None
    if not candidates:
        return ""
    cand = "\n".join(f"- {c.get('ticker')}: {c.get('name')}" for c in candidates)
    parts = [f"Трендовые акции (варианты для анализа):\n{cand}"]
    if portfolio and portfolio.get("positions"):
        held = ", ".join(f"{p.get('ticker')}×{p.get('quantity')}"
                         for p in portfolio["positions"])
        parts.append(f"\nУ меня уже есть: {held}")
    parts.append("\nКакие из этих акций перспективнее и почему?")
    return _complete(_SYS_ADVICE, "\n".join(parts))


def analyze_trends(candidates: list[dict]) -> str | None:
    if not settings.openrouter_api_key:
        return None
    if not candidates:
        return ""
    cand = "\n".join(f"- {c.get('ticker')}: {c.get('name')}" for c in candidates)
    return _complete(_SYS_TRENDS, f"Трендовые акции:\n{cand}\n\nДай краткий разбор.")
