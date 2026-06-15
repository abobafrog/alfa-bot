from .alfa import AlfaConnector
from .base import BrokerConnector

CONNECTORS: dict[str, BrokerConnector] = {
    "alfa": AlfaConnector(),
    "alfa_stub": AlfaConnector(),   # старые подключения тоже идут на реальный фетч
}

__all__ = ["BrokerConnector", "AlfaConnector", "CONNECTORS"]
