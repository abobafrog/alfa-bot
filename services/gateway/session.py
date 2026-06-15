"""Эфемерная live-view браузерная сессия (живёт только внутри browser-gateway).

Состав одной сессии: X-дисплей (Xvfb) + VNC (x11vnc) + noVNC (websockify) +
headful Chromium (Playwright), отрендеренный на этот дисплей. Пользователь видит
окно через noVNC и входит сам. После успешного входа сессия УНИЧТОЖАЕТСЯ —
наружу отдаётся только storage_state (его шифрует worker)."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import secrets
import signal
import subprocess
import time

from shared.config import settings

log = logging.getLogger("gateway.session")


class BrowserLiveSession:
    def __init__(self, connection_id: str, slot: int, pw):
        self.connection_id = connection_id
        self.slot = slot
        self._pw = pw                       # общий async_playwright инстанс gateway
        self.display = settings.display_base + slot
        self.vnc_port = settings.vnc_port_base + slot
        self.novnc_port = settings.novnc_port_base + slot
        self.password = secrets.token_hex(4)   # 8 hex (лимит VNC-пароля)
        self.created_at = time.time()
        self.live_view_url: str | None = None

        self._procs: list[subprocess.Popen] = []
        self._pwfile: str | None = None
        self._browser = None
        self._context = None
        self._page = None
        self._responses: list[dict] = []   # съёмка JSON-ответов (для разработки)

    # ── запуск ──
    async def start(self) -> None:
        self._cleanup_stale_x()
        self._start_xvfb()
        self._start_x11vnc()
        self._start_websockify()
        await self._launch_browser()
        self.live_view_url = self._build_live_view_url()
        log.info("[%s] live-view готов (slot=%d): %s",
                 self.connection_id, self.slot, self.live_view_url)

    def _build_live_view_url(self) -> str:
        # resize=scale — весь удалённый экран вписывается в дисплей клиента
        # (важно для мобильных: иначе форма обрезается).
        q = (f"vnc.html?autoconnect=true&resize=scale"
             f"&path=websockify&password={self.password}")
        # Публичный Cloudflare-туннель (доступен из интернета) — если поднят.
        host = _cloudflared_host()
        if host:
            return f"https://{host}/{q}"
        # Иначе localhost / LAN-IP с проброшенным портом noVNC.
        return (f"{settings.live_view_scheme}://{settings.live_view_host}:"
                f"{self.novnc_port}/{q}")

    async def _launch_browser(self) -> None:
        env = {**os.environ, "DISPLAY": f":{self.display}"}
        w = settings.screen_geometry.rsplit("x", 1)[0]
        # уникальный порт на сессию — чтобы зависший старый Chromium не блокировал
        # следующий вход (иначе «через раз» CDP не поднимается → нет ссылки)
        import socket
        with socket.socket() as _s:
            _s.bind(("127.0.0.1", 0))
            port = _s.getsockname()[1]
        exe = self._pw.chromium.executable_path
        prof = f"/tmp/cdp-{self.connection_id}"
        # отключаем менеджер паролей → нет всплывашки «сохранить пароль?»
        try:
            os.makedirs(prof + "/Default", exist_ok=True)
            import json as _json
            with open(prof + "/Default/Preferences", "w", encoding="utf-8") as f:
                _json.dump({"credentials_enable_service": False,
                            "profile": {"password_manager_enabled": False}}, f)
        except Exception:  # noqa: BLE001
            pass
        # App-режим: окно БЕЗ вкладок и адресной строки (только страница входа).
        # Запускаем напрямую, подключаемся по CDP — так можно забрать storage_state.
        self._spawn([
            exe,
            f"--app={settings.alfa_login_url}",
            f"--user-data-dir={prof}",
            f"--remote-debugging-port={port}",
            "--no-sandbox", "--disable-dev-shm-usage",
            f"--window-size={w}", "--window-position=0,0",
            "--no-first-run", "--no-default-browser-check",
            "--password-store=basic",
            # --test-type убирает жёлтые инфобары ("unsupported flag", "API keys")
            "--test-type", "--disable-infobars", "--disable-translate",
        ], env=env)

        for _ in range(60):
            try:
                self._browser = await self._pw.chromium.connect_over_cdp(
                    f"http://127.0.0.1:{port}")
                break
            except Exception:  # noqa: BLE001
                await asyncio.sleep(0.25)
        else:
            raise RuntimeError("CDP Chromium не поднялся")

        self._context = (self._browser.contexts[0] if self._browser.contexts
                         else await self._browser.new_context())
        for _ in range(60):
            if self._context.pages:
                self._page = self._context.pages[0]
                break
            await asyncio.sleep(0.1)
        else:
            self._page = await self._context.new_page()

        if settings.capture_portfolio:
            self._page.on("response", self._on_response)
        # Любая новая вкладка/попап — сразу закрываем (в app-режиме их и так нет).
        self._context.on("page", lambda p: asyncio.create_task(self._kill_extra(p)))
        # дождаться загрузки страницы входа; если нет — навигируем сами (страховка
        # от about:blank, когда --app не успел навигировать)
        for _ in range(20):
            if "alfabank" in (self._page.url or ""):
                break
            await asyncio.sleep(0.25)
        else:
            try:
                await self._page.goto(settings.alfa_login_url,
                                      wait_until="domcontentloaded")
            except Exception:  # noqa: BLE001
                pass
        await self._inject_center_css()

    # CSS: центрируем карточку входа по середине экрана (а не вверху).
    _CENTER_CSS = (
        # карточка по центру + лёгкая адаптация под Альфу (красный акцент)
        "[class*='investments_form__']{position:fixed!important;top:50%!important;"
        "left:50%!important;transform:translate(-50%,-50%)!important;margin:0!important;"
        "display:flex!important;flex-direction:column!important;"
        "justify-content:center!important;height:auto!important;max-height:96vh!important;"
        "width:auto!important;max-width:92vw!important;background:#fff!important;"
        "border-top:4px solid #EF3124!important;border-radius:16px!important;"
        "box-shadow:0 10px 40px rgba(0,0,0,.12)!important;padding:24px 20px!important;"
        "box-sizing:border-box!important;}"
        # крупнее поля ввода
        "[class*='input__input']{font-size:19px!important;min-height:64px!important;}"
        "[class*='form-control__inner']{min-height:64px!important;}"
        # крупнее кнопка «Войти»
        "[class*='investments_form__'] button[type='submit']{min-height:58px!important;"
        "font-size:18px!important;border-radius:12px!important;}")

    async def _inject_center_css(self) -> None:
        js = ("(function(){var c=" + repr(self._CENTER_CSS) + ";"
              "function add(){var s=document.getElementById('__center');"
              "if(!s){s=document.createElement('style');s.id='__center';"
              "(document.head||document.documentElement).appendChild(s);}"
              "s.textContent=c;}"
              "add();document.addEventListener('DOMContentLoaded',add);"
              "setInterval(add,1000);})()")
        try:                                  # на будущие навигации (2FA и т.п.)
            await self._context.add_init_script(js)
        except Exception:  # noqa: BLE001
            pass
        try:                                  # дождаться текущей и вколоть сразу
            await self._page.wait_for_load_state("domcontentloaded", timeout=15_000)
        except Exception:  # noqa: BLE001
            pass
        try:
            await self._page.evaluate(js)
        except Exception:  # noqa: BLE001
            pass

    async def _kill_extra(self, page) -> None:
        if page is not self._page:
            try:
                await page.close()
            except Exception:  # noqa: BLE001
                pass

    # ── съёмка (только при CAPTURE_PORTFOLIO) ──
    def _on_response(self, response) -> None:
        # Реальное чтение тела — корутина, поэтому планируем задачу в loop'е.
        asyncio.create_task(self._save_response(response))

    async def _save_response(self, response) -> None:
        try:
            ct = response.headers.get("content-type", "")
            if "application/json" not in ct:
                return
            body = await response.text()
            self._responses.append({
                "url": response.url,
                "status": response.status,
                "body": body[:300_000],
            })
        except Exception:  # noqa: BLE001
            pass

    async def capture(self, out_dir: str = "/app/captures") -> None:
        """Снять залогиненную страницу портфеля: HTML + скриншот + JSON-ответы."""
        try:
            os.makedirs(out_dir, exist_ok=True)
            try:
                await self._page.wait_for_load_state("networkidle", timeout=10_000)
            except Exception:  # noqa: BLE001
                pass
            ts = time.strftime("%Y%m%d-%H%M%S")
            with open(f"{out_dir}/portfolio-{ts}.html", "w", encoding="utf-8") as f:
                f.write(await self._page.content())
            await self._page.screenshot(
                path=f"{out_dir}/portfolio-{ts}.png", full_page=True)
            with open(f"{out_dir}/network-{ts}.json", "w", encoding="utf-8") as f:
                json.dump(self._responses, f, ensure_ascii=False, indent=2)
            log.info("[%s] съёмка портфеля сохранена в %s (ts=%s, %d ответов)",
                     self.connection_id, out_dir, ts, len(self._responses))
        except Exception as e:  # noqa: BLE001
            log.warning("[%s] съёмка не удалась: %s", self.connection_id, e)

    # ── статус ──
    async def is_logged_in(self) -> bool:
        try:
            url = self._page.url
            # Ещё на странице авторизации (или промежуточный redirect) → не вошли.
            if settings.alfa_auth_host_part in url or url == "about:blank":
                return False
            # Ушли с домена авторизации в приложение → вход выполнен.
            # (URL терминала пока неизвестен, поэтому факт ухода с auth-домена —
            #  достаточный признак; /portfolio и селектор оставлены как заметка.)
            return True
        except Exception:  # noqa: BLE001
            return False

    def is_expired(self) -> bool:
        return time.time() - self.created_at > settings.auth_timeout_seconds

    async def storage_state(self) -> dict:
        return await self._context.storage_state()

    # ── уничтожение ──
    async def destroy(self) -> None:
        try:
            if self._context:
                await self._context.close()
            if self._browser:
                await self._browser.close()
        except Exception as e:  # noqa: BLE001
            log.warning("[%s] закрытие браузера: %s", self.connection_id, e)
        for p in self._procs:
            _terminate(p)
        self._procs.clear()
        if self._pwfile and os.path.exists(self._pwfile):
            try:
                os.remove(self._pwfile)
            except OSError:
                pass
        log.info("[%s] сессия уничтожена (slot=%d)", self.connection_id, self.slot)

    # ── системные процессы ──
    def _cleanup_stale_x(self) -> None:
        for path in (f"/tmp/.X{self.display}-lock",
                     f"/tmp/.X11-unix/X{self.display}"):
            try:
                os.remove(path)
            except OSError:
                pass

    def _start_xvfb(self) -> None:
        self._spawn(["Xvfb", f":{self.display}", "-screen", "0",
                     settings.screen_geometry, "-nolisten", "tcp"])
        env = {**os.environ, "DISPLAY": f":{self.display}"}
        for _ in range(50):
            if subprocess.run(["xdpyinfo"], env=env, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL).returncode == 0:
                return
            time.sleep(0.1)
        raise RuntimeError("Xvfb не запустился")

    def _start_x11vnc(self) -> None:
        self._pwfile = f"/tmp/vncpw-{self.connection_id}"
        subprocess.run(["x11vnc", "-storepasswd", self.password, self._pwfile],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       check=True)
        self._spawn(["x11vnc", "-display", f":{self.display}",
                     "-rfbport", str(self.vnc_port), "-rfbauth", self._pwfile,
                     "-localhost", "-forever", "-shared", "-quiet", "-noxdamage"])

    def _start_websockify(self) -> None:
        self._spawn(["websockify", "--web=/usr/share/novnc",
                     str(self.novnc_port), f"localhost:{self.vnc_port}"])
        time.sleep(0.5)

    def _spawn(self, cmd: list[str], env: dict | None = None) -> None:
        self._procs.append(subprocess.Popen(
            cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            preexec_fn=os.setsid))


_TUNNEL_RE = re.compile(r"https://([a-z0-9-]+\.trycloudflare\.com)")
_tunnel_host_cache: str | None = None


def _cloudflared_host() -> str | None:
    """Публичный хост быстрого Cloudflare-туннеля из его лог-файла (кэшируется)."""
    global _tunnel_host_cache
    if _tunnel_host_cache:
        return _tunnel_host_cache
    path = settings.cloudflared_log_path
    if not path or not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8", errors="ignore") as f:
            matches = _TUNNEL_RE.findall(f.read())
        if matches:
            _tunnel_host_cache = matches[-1]
            return _tunnel_host_cache
    except OSError:
        pass
    return None


def _terminate(p: subprocess.Popen) -> None:
    try:
        os.killpg(os.getpgid(p.pid), signal.SIGTERM)
        p.wait(timeout=5)
    except Exception:  # noqa: BLE001
        try:
            os.killpg(os.getpgid(p.pid), signal.SIGKILL)
        except Exception:  # noqa: BLE001
            pass
