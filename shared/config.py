"""Единая конфигурация всех сервисов (читается из окружения / .env)."""
from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # --- Инфраструктура ---
    database_url: str = "postgresql+psycopg2://app:app@postgres:5432/app"
    redis_url: str = "redis://redis:6379/0"

    # --- Telegram ---
    bot_token: str = ""

    # --- Browser Gateway (отдельный сервис с Playwright + X11/noVNC) ---
    gateway_url: str = "http://gateway:8000"

    # --- Vault (AES-256-GCM master key, 32 байта в base64) ---
    vault_master_key_b64: str = ""

    # --- Browser Worker ---
    # MOCK_LOGIN=true — вход эмулируется (для локального теста без реальной Альфы).
    # MOCK_LOGIN=false — реальный live-view браузер (Xvfb + x11vnc + noVNC).
    mock_login: bool = True
    alfa_login_url: str = (
        "https://invest.auth.alfabank.ru/passport/cerberus-mini-blue/"
        "dashboard-blue/ad-username-password?response_type=code"
        "&client_id=adirect-webpro&scope=openid%20adirect-webpro"
        "&acr_values=ad-username-password&non_authorized_user=true")
    # Пока URL содержит этот хост — пользователь ещё на странице авторизации.
    # Как только браузер уйдёт с него в приложение — считаем, что вход выполнен.
    alfa_auth_host_part: str = "auth.alfabank.ru"
    # Доп. положительные признаки входа (если приложение их даёт):
    alfa_logged_in_selector: str = "[data-test='portfolio-total']"
    alfa_logged_in_url_part: str = "/portfolio"
    auth_timeout_seconds: int = 300

    # Временная съёмка залогиненной страницы портфеля (для разработки парсера).
    # Файлы пишутся в /app/captures (примонтирован на ./captures хоста).
    capture_portfolio: bool = False

    # Порог (%) изменения цены позиции между проверками, при котором шлём
    # уведомление «акция выросла/упала». Сравниваются соседние снимки.
    alert_change_pct: float = 5.0

    # --- ИИ-советы (OpenRouter, OpenAI-совместимый API) ---
    openrouter_api_key: str = ""
    # бесплатная модель по умолчанию (можно сменить на любую :free с OpenRouter)
    openrouter_model: str = "google/gemma-4-31b-it:free"

    # ── Live-view (noVNC) ──
    # Хост/схема, по которым пользователь откроет окно браузера.
    # Локально: localhost. В проде: публичный домен за TLS+reverse-proxy.
    live_view_host: str = "localhost"
    live_view_scheme: str = "http"
    # Если задан — gateway вытащит публичный https-URL быстрого Cloudflare-туннеля
    # из его лог-файла и будет отдавать ссылку на него (доступно из интернета).
    # Пусто → используется live_view_host:порт (localhost / LAN).
    cloudflared_log_path: str = ""
    # Сколько одновременных live-сессий поддерживает один worker (= число
    # опубликованных noVNC-портов). Слоты выделяются через Redis.
    max_live_sessions: int = 3
    display_base: int = 90        # X-дисплеи :90, :91, ...
    vnc_port_base: int = 5900     # x11vnc слушает localhost:5900+slot
    novnc_port_base: int = 6080   # websockify/noVNC публикуется на 6080+slot
    # Узкий портрет под телефон: при resize=scale на телефоне масштаб ~1:1 →
    # форма крупная и читаемая, зум почти не нужен. Для ПК — SCREEN_GEOMETRY.
    screen_geometry: str = "480x1000x24"

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()
