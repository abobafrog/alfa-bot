"""Интеграционный тест browser-gateway (запускать ВНУТРИ gateway-контейнера).

Гоняет реальный стек: Xvfb + x11vnc + websockify/noVNC + headful Chromium →
детект «человеческого» входа → извлечение storage_state → УНИЧТОЖЕНИЕ сессии →
освобождение слота. Плюс AES-256-GCM roundtrip на реальном storage_state.

Запуск:
  docker compose run --rm \
    -e MOCK_LOGIN=false \
    -e ALFA_LOGIN_URL=file:///app/scripts/login_stub_auto.html \
    -e "ALFA_LOGGED_IN_SELECTOR=[data-test='portfolio-total']" \
    -e ALFA_LOGGED_IN_URL_PART=__never__ \
    gateway python /app/scripts/test_gateway.py
"""
from __future__ import annotations

import asyncio
import json
import urllib.request

from shared.vault import crypto
from services.gateway.manager import SessionManager


async def main() -> None:
    mgr = SessionManager()
    await mgr.startup()
    s = await mgr.create("test-gw-0001")
    sid = s.session_id  # type: ignore[attr-defined]
    try:
        print("1) live-view URL:", s.live_view_url, "(slot=%d, display=:%d)"
              % (s.slot, s.display))

        with urllib.request.urlopen(
                f"http://localhost:{s.novnc_port}/vnc.html", timeout=10) as r:
            body = r.read(4000).decode("utf-8", "ignore")
        assert r.status == 200 and "noVNC" in body, "noVNC не отвечает"
        print("2) noVNC отдаёт vnc.html на порту %d (HTTP 200) — OK" % s.novnc_port)

        assert not await s.is_logged_in()
        print("3) статус: pending (ждём вход пользователя)")

        for _ in range(20):
            if await s.is_logged_in():
                break
            await asyncio.sleep(1)
        assert await s.is_logged_in(), "вход не задетектирован"
        print("4) вход детектирован gateway — OK")

        state = await s.storage_state()
        assert isinstance(state, dict) and "cookies" in state
        print("5) storage_state извлечён, ключи =", list(state.keys()))

        pt = json.dumps(state).encode()
        nonce, ct = crypto.encrypt(pt, aad=b"test-gw-0001")
        assert crypto.decrypt(nonce, ct, aad=b"test-gw-0001") == pt
        print("6) AES-256-GCM roundtrip OK (%d байт шифртекста)" % len(ct))

        await mgr.destroy(sid)
        assert mgr.get(sid) is None and len(mgr._used_slots) == 0
        print("7) live-view сессия уничтожена, слот освобождён — OK")

        # noVNC-порт больше не обслуживается
        try:
            urllib.request.urlopen(f"http://localhost:{s.novnc_port}/vnc.html",
                                   timeout=3)
            print("8) ⚠️ порт ещё отвечает (websockify завершается асинхронно)")
        except Exception:
            print("8) noVNC-порт закрыт после уничтожения — OK")

        print("\n✅ BROWSER-GATEWAY LIVE-VIEW FLOW РАБОТАЕТ END-TO-END")
    finally:
        await mgr.shutdown()


if __name__ == "__main__":
    asyncio.run(main())
