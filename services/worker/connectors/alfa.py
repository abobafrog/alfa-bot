"""Реальный коннектор Альфа-Инвестиции.

Портфель достаётся headless-браузером в gateway по сохранённой (зашифрованной)
сессии: открывается терминал invest.alfabank.ru, проходится онбординг, читается
грид позиций. Worker остаётся тонким — только HTTP-вызов к gateway.
"""
from __future__ import annotations

from .. import gateway_client as gw
from .base import BrokerConnector


class AlfaConnector(BrokerConnector):
    name = "alfa"

    def fetch_portfolio(self, storage_state: dict) -> dict:
        return gw.fetch(storage_state)
