"""Вспомогательное для хендлеров бота."""
from __future__ import annotations

from contextlib import suppress

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery


async def drop_message(cq: CallbackQuery) -> None:
    """Удалить сообщение, на кнопку которого нажали (чтобы чат не рос).

    Гасит ошибки: сообщение уже удалено / старше 48ч / нельзя удалить.
    """
    with suppress(TelegramBadRequest):
        await cq.message.delete()
