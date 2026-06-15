"""Абстракция доступа к брокеру. Реализация может быть на Playwright или на
официальном API — для остальной системы разницы нет (Zero-coupling)."""
from __future__ import annotations

from abc import ABC, abstractmethod


class BrokerConnector(ABC):
    name: str

    @abstractmethod
    def fetch_portfolio(self, storage_state: dict) -> dict:
        """По расшифрованной сессии вернуть портфель в формате:

        {
          "portfolio_value": float,
          "currency": str,
          "positions": [
            {"ticker","name","quantity","value","day_change_pct","sector"}
          ],
          "profit_loss": float
        }
        """
