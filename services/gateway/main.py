"""browser-gateway — HTTP-сервис управления live-view браузерными сессиями.

Внутренний сервис (вызывает только worker). Наружу пользователю отдаётся лишь
noVNC-порт окна входа. storage_state возвращается worker'у один раз — в момент
finalize, после чего сессия уничтожается.
"""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from shared.config import settings

from .manager import NoFreeSlot, SessionManager

logging.basicConfig(level=logging.INFO)
manager = SessionManager()


@asynccontextmanager
async def lifespan(app: FastAPI):
    await manager.startup()
    sweeper = asyncio.create_task(manager.sweep_expired())
    try:
        yield
    finally:
        sweeper.cancel()
        await manager.shutdown()


app = FastAPI(title="browser-gateway", lifespan=lifespan)


class CreateReq(BaseModel):
    connection_id: str


class FetchReq(BaseModel):
    storage_state: dict


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/sessions")
async def create_session(req: CreateReq):
    try:
        s = await manager.create(req.connection_id)
    except NoFreeSlot as e:
        raise HTTPException(status_code=503, detail=str(e))
    return {"session_id": s.session_id, "live_view_url": s.live_view_url}


@app.post("/fetch")
async def fetch_portfolio(req: FetchReq):
    """Headless-фетч портфеля по сохранённой сессии (этап 2)."""
    return await manager.fetch_portfolio(req.storage_state)


@app.post("/trends")
async def fetch_trends(req: FetchReq):
    """Рыночные тренды (топы) по сохранённой сессии."""
    return await manager.fetch_trends(req.storage_state)


@app.post("/userinfo")
async def fetch_userinfo(req: FetchReq):
    """Профиль пользователя (ФИО) по сохранённой сессии."""
    return await manager.fetch_userinfo(req.storage_state)


@app.post("/operations")
async def fetch_operations(req: FetchReq):
    """История операций по сохранённой сессии."""
    return await manager.fetch_operations(req.storage_state)


@app.get("/sessions/{session_id}")
async def session_status(session_id: str):
    s = manager.get(session_id)
    if s is None:
        return {"status": "gone"}
    if await s.is_logged_in():
        return {"status": "logged_in"}
    if s.is_expired():
        return {"status": "expired"}
    return {"status": "pending"}


@app.post("/sessions/{session_id}/finalize")
async def finalize_session(session_id: str):
    """Отдать storage_state и УНИЧТОЖИТЬ сессию (live-view исчезает)."""
    s = manager.get(session_id)
    if s is None:
        raise HTTPException(status_code=404, detail="session not found")
    if not await s.is_logged_in():
        raise HTTPException(status_code=409, detail="not logged in yet")
    state = await s.storage_state()
    if settings.capture_portfolio:
        await s.capture()
    await manager.destroy(session_id)
    return {"storage_state": state}


@app.delete("/sessions/{session_id}")
async def delete_session(session_id: str):
    await manager.destroy(session_id)
    return {"status": "destroyed"}
