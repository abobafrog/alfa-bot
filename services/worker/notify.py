"""Отправка сообщений пользователю напрямую через Telegram Bot API
(воркер не тянет aiogram — достаточно одного HTTP-вызова)."""
from __future__ import annotations

import logging

from shared.config import settings
from shared.premium_emoji import pe

log = logging.getLogger("notify")


def notify_user(tg_user_id: int, text: str,
                reply_markup: dict | None = None) -> int | None:
    """Отправить сообщение. → message_id отправленного сообщения (или None)."""
    if not settings.bot_token:
        log.warning("BOT_TOKEN не задан — пропускаю уведомление")
        return None
    try:
        import httpx  # ленивый импорт: не нужен producer'у (боту)
        payload = {"chat_id": tg_user_id, "text": pe(text), "parse_mode": "HTML"}
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        r = httpx.post(
            f"https://api.telegram.org/bot{settings.bot_token}/sendMessage",
            json=payload,
            timeout=10,
        )
        return r.json().get("result", {}).get("message_id")
    except Exception as e:  # noqa: BLE001
        log.warning("Не удалось отправить уведомление %s: %s", tg_user_id, e)
        return None


def delete_message(tg_user_id: int, message_id: int | None) -> None:
    """Удалить сообщение (например, ссылку на окно входа после завершения)."""
    if not settings.bot_token or not message_id:
        return
    try:
        import httpx
        httpx.post(
            f"https://api.telegram.org/bot{settings.bot_token}/deleteMessage",
            json={"chat_id": tg_user_id, "message_id": message_id},
            timeout=10,
        )
    except Exception:  # noqa: BLE001
        pass
