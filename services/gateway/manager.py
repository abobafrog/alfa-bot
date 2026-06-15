"""Реестр live-view сессий и распределение слотов внутри gateway."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import uuid

from shared.config import settings

from .alfa_parse import parse_portfolio
from .session import BrowserLiveSession

log = logging.getLogger("gateway.manager")

TERMINAL_URL = "https://invest.alfabank.ru/"
# Постоянный профиль браузера (на диске) для headless-фетча портфеля.
# Сохраняет IndexedDB → ключ электронной подписи (alfadirect-sign) переиспользуется,
# поэтому терминал НЕ перевыпускает сертификат при каждом фетче (нет SMS на отзыв).
PROFILE_DIR = "/app/profile"


class NoFreeSlot(Exception):
    pass


def _clean_state(storage_state: dict) -> dict:
    """Убрать битые cookie (без domain/path) — иначе new_context падает."""
    ss = dict(storage_state or {})
    ss["cookies"] = [c for c in ss.get("cookies", [])
                     if c.get("domain") and c.get("path")]
    return ss


class SessionManager:
    def __init__(self) -> None:
        self._pw = None
        self._sessions: dict[str, BrowserLiveSession] = {}
        self._used_slots: set[int] = set()
        self._lock = asyncio.Lock()
        # постоянный профиль для фетча портфеля + сериализация (один контекст)
        self._pctx = None
        self._plock = asyncio.Lock()

    async def startup(self) -> None:
        from playwright.async_api import async_playwright
        self._pw = await async_playwright().start()
        log.info("Playwright запущен в gateway")

    async def shutdown(self) -> None:
        for sid in list(self._sessions):
            await self.destroy(sid)
        if self._pctx is not None:
            try:
                await self._pctx.close()
            except Exception:  # noqa: BLE001
                pass
        if self._pw:
            await self._pw.stop()

    async def _persistent_context(self):
        """Единый постоянный браузер-контекст на диске (профиль переживает фетчи)."""
        if self._pctx is None:
            self._pctx = await self._pw.chromium.launch_persistent_context(
                PROFILE_DIR, headless=True,
                args=["--no-sandbox", "--disable-dev-shm-usage"], locale="ru-RU")

            async def _block(route):
                try:
                    await route.abort()
                except Exception:  # noqa: BLE001
                    pass

            # ГЛАВНОЕ против SMS: терминал при загрузке зовёт sign-api/.../otp,
            # который шлёт SMS-код на отзыв сертификата. Подпись нужна только для
            # операций (заявок/переводов), а не для просмотра позиций — режем её.
            await self._pctx.route("**/sign-api/**", _block)
        return self._pctx

    async def _seed_session(self, ctx, storage_state: dict) -> None:
        """Влить cookies + localStorage из сохранённой сессии в постоянный профиль.
        IndexedDB (ключ подписи) при этом НЕ трогаем — он копится в профиле сам."""
        cookies = storage_state.get("cookies", [])
        if cookies:
            try:
                await ctx.add_cookies(cookies)
            except Exception:  # noqa: BLE001
                pass
        for origin in storage_state.get("origins", []):
            items = origin.get("localStorage", [])
            if not items:
                continue
            page = await ctx.new_page()
            try:
                await page.goto(origin["origin"] + "/robots.txt",
                                wait_until="domcontentloaded", timeout=20_000)
                await page.evaluate(
                    "(items)=>{for(const it of items){try{localStorage.setItem("
                    "it.name,it.value)}catch(e){}}}", items)
            except Exception:  # noqa: BLE001
                pass
            finally:
                await page.close()

    async def create(self, connection_id: str) -> BrowserLiveSession:
        async with self._lock:
            slot = next((s for s in range(settings.max_live_sessions)
                         if s not in self._used_slots), None)
            if slot is None:
                raise NoFreeSlot("Все live-view слоты заняты")
            self._used_slots.add(slot)
        session = BrowserLiveSession(connection_id, slot, self._pw)
        session_id = uuid.uuid4().hex
        try:
            await session.start()
        except Exception:
            self._used_slots.discard(slot)
            raise
        self._sessions[session_id] = session
        session.session_id = session_id  # type: ignore[attr-defined]
        return session

    def get(self, session_id: str) -> BrowserLiveSession | None:
        return self._sessions.get(session_id)

    async def destroy(self, session_id: str) -> None:
        session = self._sessions.pop(session_id, None)
        if session is None:
            return
        await session.destroy()
        self._used_slots.discard(session.slot)

    async def fetch_portfolio(self, storage_state: dict) -> dict:
        """Headless-фетч портфеля по сохранённой сессии (этап 2).

        Открывает терминал Альфы с storage_state, закрывает модалку быстрого
        входа, ждёт вызовов API позиций и парсит их. При CAPTURE_PORTFOLIO
        дополнительно дампит все ответы API в /app/captures для отладки парсера.
        """
        responses: list[dict] = []
        ws_frames: list[str] = []
        async with self._plock:                      # один фетч за раз на профиле
            ctx = await self._persistent_context()
            await self._seed_session(ctx, storage_state)
            page = await ctx.new_page()

            async def _save(r):
                try:
                    if ("invest.alfabank.ru/api" in r.url
                            and "application/json" in r.headers.get("content-type", "")):
                        responses.append({"url": r.url, "status": r.status,
                                          "body": (await r.text())[:1_000_000]})
                except Exception:  # noqa: BLE001
                    pass

            req_urls: list[str] = []

            def _on_ws(ws):
                req_urls.append(f"WEBSOCKET {ws.url}")
                ws.on("framereceived", lambda payload: ws_frames.append(
                    payload if isinstance(payload, str) else ""))

            page.on("response", lambda r: asyncio.create_task(_save(r)))
            page.on("request", lambda r: req_urls.append(f"{r.resource_type} {r.url}"))
            page.on("websocket", _on_ws)

            try:
                await page.goto(TERMINAL_URL, wait_until="domcontentloaded", timeout=60_000)
                await self._dismiss_onboarding(page)
                try:
                    await page.wait_for_load_state("networkidle", timeout=20_000)
                except Exception:  # noqa: BLE001
                    pass
                await asyncio.sleep(6)

                if settings.capture_portfolio:
                    await self._dump_fetch(responses, ws_frames, page)
                    try:
                        with open(f"/app/captures/reqs-{time.strftime('%H%M%S')}.txt",
                                  "w", encoding="utf-8") as f:
                            f.write("\n".join(req_urls))
                    except Exception:  # noqa: BLE001
                        pass

                return await parse_portfolio(responses, page)
            finally:
                await page.close()       # контекст НЕ закрываем — профиль живёт

    async def fetch_operations(self, storage_state: dict) -> dict:
        """История операций (покупки/продажи/дивиденды) по cookie — без терминала."""
        browser = await self._pw.chromium.launch(
            headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
        try:
            ctx = await browser.new_context(storage_state=_clean_state(storage_state), locale="ru-RU")
            base = "https://invest.alfabank.ru/api"
            # 1) субсчёт (accCode вида 13218049-000)
            tr = await ctx.request.get(f"{base}/lk/account/treaties-list", timeout=30_000)
            if not tr.ok:
                return {"status": tr.status, "operations": []}
            treaties = await tr.json()
            if not treaties:
                return {"status": 200, "operations": []}
            sub = treaties[0].get("name") or f'{treaties[0].get("treaty")}-000'
            # 2) операции
            url = (f"{base}/invest/history-api/operations?subAccount={sub}"
                   f"&assetIdType=SYMBOL_OBJECT&maxElements=50&operationTypes=E,D,S")
            r = await ctx.request.get(url, timeout=30_000)
            if not r.ok:
                return {"status": r.status, "operations": []}
            ops = (await r.json()).get("operations", [])
            return {"status": 200, "operations": ops}
        finally:
            await browser.close()

    async def fetch_userinfo(self, storage_state: dict) -> dict:
        """Профиль пользователя (ФИО и т.п.) из common/init — по cookie сессии."""
        browser = await self._pw.chromium.launch(
            headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
        try:
            context = await browser.new_context(
                storage_state=_clean_state(storage_state), locale="ru-RU")
            resp = await context.request.get(
                "https://invest.alfabank.ru/api/lk/common/init", timeout=30_000)
            if not resp.ok:
                return {"status": resp.status}
            d = await resp.json()
            return {"status": 200, "full_name": d.get("fullName"),
                    "login": d.get("login"), "email": d.get("email")}
        finally:
            await browser.close()

    async def fetch_trends(self, storage_state: dict) -> dict:
        """Лёгкий фетч рыночных трендов (без рендера страницы) — по cookie сессии."""
        browser = await self._pw.chromium.launch(
            headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
        try:
            context = await browser.new_context(
                storage_state=_clean_state(storage_state), locale="ru-RU")
            resp = await context.request.get(
                "https://invest.alfabank.ru/api/invest/"
                "trending-instruments-api/trends/instruments", timeout=30_000)
            if not resp.ok:
                return {"trends": [], "status": resp.status}
            data = await resp.json()
            items = [{"name": d.get("name"), "ticker": d.get("ticker")}
                     for d in data if d.get("ticker")][:15]
            return {"trends": items, "status": 200}
        finally:
            await browser.close()

    async def _dismiss_onboarding(self, page) -> None:
        """Закрыть модалку PIN и прокликать визард оформления (выскакивает каждый
        раз). Кликаем только кнопки навигации, выбор оставляем по умолчанию."""
        # модалка «Придумайте код для быстрого входа»
        try:
            await page.get_by_text("Пропустить", exact=False).first.click(timeout=4_000)
            await page.wait_for_timeout(800)
        except Exception:  # noqa: BLE001
            pass
        # визард «как выглядит страница»: жмём кнопку перехода, пока есть
        nav = ("Далее", "Продолжить", "Готово", "Начать", "Понятно",
               "Перейти к портфелю", "К портфелю", "Пропустить")
        for _ in range(10):
            advanced = False
            for label in nav:
                try:
                    btn = page.get_by_role("button", name=label, exact=False)
                    if await btn.count() and await btn.first.is_visible():
                        await btn.first.click(timeout=2_000)
                        await page.wait_for_timeout(1_200)
                        advanced = True
                        break
                except Exception:  # noqa: BLE001
                    continue
            if not advanced:
                break

    async def _dump_fetch(self, responses: list[dict], ws_frames: list[str], page) -> None:
        try:
            out = "/app/captures"
            os.makedirs(out, exist_ok=True)
            ts = time.strftime("%Y%m%d-%H%M%S")
            with open(f"{out}/fetch-{ts}.json", "w", encoding="utf-8") as f:
                json.dump(responses, f, ensure_ascii=False, indent=2)
            with open(f"{out}/fetch-{ts}-ws.json", "w", encoding="utf-8") as f:
                json.dump([w for w in ws_frames if w], f, ensure_ascii=False, indent=2)
            with open(f"{out}/fetch-{ts}.html", "w", encoding="utf-8") as f:
                f.write(await page.content())
            await page.screenshot(path=f"{out}/fetch-{ts}.png", full_page=True)
            log.info("fetch dump: api=%d ws=%d → %s/fetch-%s.*",
                     len(responses), len([w for w in ws_frames if w]), out, ts)
        except Exception as e:  # noqa: BLE001
            log.warning("fetch dump не удался: %s", e)

    async def sweep_expired(self) -> None:
        """Фоновая уборка протухших (никто не вошёл за timeout) сессий."""
        while True:
            await asyncio.sleep(30)
            for sid, s in list(self._sessions.items()):
                if s.is_expired():
                    log.info("[%s] протухла — уничтожаю", s.connection_id)
                    await self.destroy(sid)
