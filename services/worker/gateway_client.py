"""HTTP-клиент worker'а к browser-gateway (синхронный, httpx)."""
from __future__ import annotations

import httpx

from shared.config import settings


class GatewayError(Exception):
    pass


class NoFreeSlot(GatewayError):
    pass


def create_session(connection_id: str) -> dict:
    """→ {session_id, live_view_url}."""
    r = httpx.post(f"{settings.gateway_url}/sessions",
                   json={"connection_id": connection_id}, timeout=60)
    if r.status_code == 503:
        raise NoFreeSlot(r.json().get("detail", "no free slot"))
    r.raise_for_status()
    return r.json()


def get_status(session_id: str) -> str:
    r = httpx.get(f"{settings.gateway_url}/sessions/{session_id}", timeout=15)
    r.raise_for_status()
    return r.json()["status"]


def finalize(session_id: str) -> dict:
    """Забрать storage_state; gateway уничтожает сессию. → storage_state."""
    r = httpx.post(f"{settings.gateway_url}/sessions/{session_id}/finalize",
                   timeout=30)
    r.raise_for_status()
    return r.json()["storage_state"]


def fetch(storage_state: dict) -> dict:
    """Headless-фетч портфеля по сохранённой сессии. → портфель в нашем формате."""
    r = httpx.post(f"{settings.gateway_url}/fetch",
                   json={"storage_state": storage_state}, timeout=180)
    r.raise_for_status()
    return r.json()


def destroy(session_id: str) -> None:
    try:
        httpx.delete(f"{settings.gateway_url}/sessions/{session_id}", timeout=15)
    except Exception:  # noqa: BLE001
        pass
