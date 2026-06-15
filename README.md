# AI Portfolio Monitor — MVP

Telegram-бот для мониторинга портфеля в Альфа-Инвестициях.
Реализован **connect-flow**: пользователь подключает счёт, бот сохраняет только
**зашифрованную (AES-256-GCM) сессию браузера** — без логина, пароля и OTP.

📐 Полный дизайн (архитектура, безопасность, риски) — [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## ⚠️ Перед коммерческим запуском
1. Сохранённая сессия = доступ к счёту → мастер-ключ в KMS/HSM, не в `.env`.
2. Проверить официальный API брокера и ToS (автодоступ через браузер рискован).
3. 152-ФЗ: согласия, политика удаления, локализация БД.

---

## Сценарий (что реализовано)

```
Пользователь → Telegram → /connect
   → бот создаёт connection_id и шлёт задачу в очередь
   → Browser Worker (real mode):
        LiveView.start(): Xvfb :N + x11vnc + websockify/noVNC
        Playwright launch headful (DISPLAY=:N) → goto страница входа Альфы
   → бот присылает ссылку на окно браузера (noVNC)
   → пользователь ОТКРЫВАЕТ ссылку и входит САМ (логин/пароль/2FA — мы их не видим)
   → worker.wait_for_auth() детектит успешный вход
   → extract_storage_state() (реальная Playwright-сессия)
   → Vault.encrypt_session (AES-256-GCM) → сохранение → live-view свёрнут
   → /portfolio → бот показывает данные (AlfaConnector — тестовая заглушка)
```

### Live-view (noVNC) — как пользователь видит браузер

Headful Chromium рендерится в виртуальный X-дисплей (`Xvfb`), который
транслируется в веб через `x11vnc → websockify → noVNC`. Пользователь открывает
присланный URL вида `http://HOST:6080/vnc.html?...` и управляет настоящим
браузером прямо во вкладке. Один worker держит `MAX_LIVE_SESSIONS` слотов
(порты 6080–6082), слоты резервируются через Redis.

> ⚠️ **Прод-харднинг:** live-view идёт по plain-WebSocket с VNC-паролем. Перед
> коммерческим запуском обязательно: TLS + reverse-proxy (один домен, маршрут
> `/live/{id}` вместо публикации портов) + одноразовая авторизация ссылки +
> сетевая изоляция. Подробнее — [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) §6.

Режимы переключаются `MOCK_LOGIN`: `false` — реальный live-view; `true` — вход
эмулируется (быстрый тест без браузера и реальной Альфы).

## Сервисы

| Контейнер | Стек | Роль |
|---|---|---|
| `postgres` | PostgreSQL 16 | users, connections, encrypted_sessions, snapshots, alerts |
| `redis` | Redis 7 | брокер Celery |
| `migrate` | Alembic | прогон миграций (one-shot) |
| `bot` | aiogram 3.x | `/start /connect /disconnect /portfolio /settings /help` |
| `worker` | Playwright + Celery | connect-flow, сбор портфеля |
| `beat` | Celery beat | периодический refresh (раз в 15 мин) |

## Структура

```
альфа/
├── docker-compose.yml
├── alembic.ini
├── .env.example
├── docs/ARCHITECTURE.md
├── migrations/
│   ├── env.py
│   └── versions/0001_init.py        # users, connections, encrypted_sessions,
│                                     # portfolio_snapshots, alerts
├── shared/                          # общий слой (импортируют bot и worker)
│   ├── config.py                    # настройки из ENV/.env
│   ├── db.py                        # engine + session_scope()
│   ├── models.py                    # SQLAlchemy-модели
│   ├── crud.py                      # операции с БД
│   ├── queue.py                     # Celery app
│   └── vault/                       # ★ Encryption Vault
│       ├── crypto.py                #   AES-256-GCM
│       └── service.py               #   encrypt_session/decrypt_session/delete_session
└── services/
    ├── bot/
    │   ├── main.py                  # aiogram, long polling
    │   ├── keyboards.py             # inline-кнопки
    │   └── handlers/
    │       ├── connect.py           # /start /connect /disconnect
    │       ├── portfolio.py         # /portfolio
    │       └── settings.py          # /settings /help
    └── worker/
        ├── browser_pool.py          # ★ create_session/open_login_page/
        │                            #   wait_for_auth/extract_storage_state/destroy_context
        ├── liveview.py              # ★ Xvfb + x11vnc + websockify/noVNC, слоты в Redis
        ├── tasks.py                 # connect_account / refresh_portfolio / refresh_all
        ├── notify.py                # уведомление пользователю (Telegram API)
        └── connectors/
            ├── base.py              # BrokerConnector (заменяемый интерфейс)
            └── alfa.py              # AlfaConnector — ТЕСТОВАЯ заглушка
```

---

## Запуск

### 1. Настроить окружение
```bash
cp .env.example .env
# сгенерировать мастер-ключ Vault (32 байта, base64):
python3 -c "import os,base64;print(base64.b64encode(os.urandom(32)).decode())"
# вставить его в .env → VAULT_MASTER_KEY_B64
# вставить токен бота от @BotFather → BOT_TOKEN
# MOCK_LOGIN=true — для теста без реальной Альфы (вход эмулируется)
```

### 2. Поднять всё
```bash
docker compose up --build
```
Порядок: `postgres`/`redis` (healthcheck) → `migrate` (создаёт таблицы) →
`bot` + `worker` + `beat`.

> Порты на хосте: Postgres `5433`, Redis `6380` (чтобы не конфликтовать с
> локальными). Внутри сети контейнеры ходят по `5432`/`6379`.

### 3. В Telegram
`/start` → «Подключить Альфа» → (в MOCK вход эмулируется) → придёт
«✅ Счёт подключён» → `/portfolio`.

---

## Тестовый сценарий (без Telegram, прямой прогон пайплайна)

Проверяет регистрацию → connect → шифрование → снимок:

```bash
docker compose up -d postgres redis
docker compose run --rm migrate                 # миграции

docker compose run --rm -e MOCK_LOGIN=true bot python - <<'PY'
import asyncio, uuid
from shared.db import session_scope
from shared.crud import upsert_user, create_connection, get_active_connection, latest_snapshot
from shared.vault import decrypt_session
from services.worker.tasks import _connect_account

with session_scope() as db:
    u = upsert_user(db, 777001, "tester")
    cid = str(create_connection(db, u.id, connector="alfa_stub").id)

asyncio.run(_connect_account(cid))               # весь connect-flow (MOCK)

with session_scope() as db:
    print("status:", get_active_connection(db, 777001).status)         # active
    print("session cookies:", [c["name"] for c in decrypt_session(db, cid)["cookies"]])
    s = latest_snapshot(db, cid)
    print("portfolio:", float(s.total_value), s.currency, "positions:", len(s.positions))
PY
```

Через очередь (как делает бот): `celery_app.send_task("worker.tasks.connect_account", args=[cid])`.

### Проверка live-view стека (real mode, без реальной Альфы)

Поднимает настоящий headful Chromium в noVNC на тестовой странице входа и
прогоняет детект входа → извлечение storage_state → шифрование:

```bash
docker compose up -d redis
docker compose run --rm --service-ports \
  -e MOCK_LOGIN=false \
  -e ALFA_LOGIN_URL=file:///app/scripts/login_stub.html \
  -e "ALFA_LOGGED_IN_SELECTOR=[data-test='portfolio-total']" \
  -e ALFA_LOGGED_IN_URL_PART=__never__ \
  worker python /app/scripts/test_liveview.py
```

### Переход в боевой режим
- `MOCK_LOGIN=false` + реальные `ALFA_LOGIN_URL`, `ALFA_LOGGED_IN_SELECTOR`,
  `ALFA_LOGGED_IN_URL_PART` (маркеры пост-логин страницы Альфы).
- Live-view за TLS + reverse-proxy + одноразовая авторизация ссылки.
- Реализовать парсинг портфеля в `services/worker/connectors/alfa.py`
  (или подключить официальный API через новый `BrokerConnector`).
```
