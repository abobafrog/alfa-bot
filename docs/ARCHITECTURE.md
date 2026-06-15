# AI Portfolio Monitor — Архитектура

> Коммерческий Telegram-бот для мониторинга инвестиционного портфеля
> в Альфа-Инвестициях с умной аналитикой, уведомлениями и AI-объяснениями.

---

## 0. Критические оговорки (читать первыми)

1. **Сохранённая сессия = предъявительский доступ к счёту.** cookies + localStorage
   функционально эквивалентны паролю. Vault должен защищаться как хранилище
   платёжных секретов: ключ — только в KMS/HSM, не в `.env`. См. §6.
2. **ToS брокера.** Автоматический доступ через Playwright, вероятно, нарушает
   пользовательское соглашение. Приоритет — **официальный API**, если он есть.
   Browser Worker спроектирован как заменяемый коннектор (интерфейс `BrokerConnector`).
3. **152-ФЗ / ПДн.** Нужны согласие на обработку, политика хранения, право на
   удаление, локализация БД в РФ (если аудитория — РФ).
4. **AI не даёт финсоветов.** Только аналитика и объяснения. Дисклеймер в каждом
   AI-ответе. См. §8.
5. **Только чтение.** Система не исполняет сделки, не выводит средства. Browser
   Worker имеет разрешённый allowlist маршрутов (read-only эндпоинты портфеля).

---

## 1. Высокоуровневая архитектура

```
                        ┌────────────────┐
   Telegram  ───────────►  Bot Service   │  aiogram 3.x
                        │  (webhook)     │  — UI, команды, inline-кнопки
                        └───────┬────────┘
                                │ internal HTTP (mTLS) / JWT
                        ┌───────▼────────┐
                        │  API Backend   │  FastAPI
                        │  (API Gateway) │  — бизнес-логика, авторизация,
                        └──┬───┬───┬──┬──┘     rate-limit, биллинг
            ┌──────────────┘   │   │  └──────────────┐
            │                  │   │                 │
     ┌──────▼─────┐    ┌───────▼┐ ┌▼──────────┐ ┌────▼────────┐
     │ PostgreSQL │    │  Redis  │ │ AI Engine │ │  Vault svc  │
     │ (app data) │    │ cache + │ │ (LLM) ──► │ │ (KMS/crypto)│
     └────────────┘    │ broker  │ │ Anthropic │ └──────┬──────┘
                       └────┬────┘ └───────────┘        │
                            │ Celery / RabbitMQ         │ запрос на
                       ┌────▼─────────────┐             │ decrypt сессии
                       │  Browser Worker  │◄────────────┘ (короткоживущий)
                       │  Playwright pool │
                       └────────┬─────────┘
                                │ HTTPS (read-only)
                          Alfa-Investments
```

Каждый блок — **отдельный сервис/контейнер** с минимальными правами (Zero Trust):
ни один сервис не доверяет другому без аутентификации; секреты выдаются точечно
и на короткое время.

### Поток подключения брокера (connect)
1. Бот → API: «начать connect» → API создаёт `connect_session` (TTL 10 мин), отдаёт
   одноразовую ссылку/токен.
2. Browser Worker поднимает изолированный контекст Playwright, пользователь сам
   логинится (логин/пароль/2FA) — **через свой канал, минуя наши логи**.
3. После успешного входа Worker извлекает `storage_state` (cookies + localStorage).
4. Worker → Vault: зашифровать `storage_state` (AES-256-GCM, ключ из KMS).
5. В PostgreSQL пишется только **ciphertext + метаданные** (никаких секретов).
6. Пароль/SMS **никогда не покидают браузер пользователя и не сохраняются**.

### Поток сбора данных (refresh)
1. Celery beat ставит задачу `refresh_portfolio(account_id)`.
2. Worker → Vault: decrypt сессии (в память, на время задачи).
3. Worker открывает read-only эндпоинты, парсит позиции.
4. Сырые данные → API → нормализация → PostgreSQL (snapshots).
5. Analytics считает метрики → правила уведомлений → очередь сообщений → Bot.

---

## 2. Структура проекта (monorepo)

```
ai-portfolio-monitor/
├── docker-compose.yml
├── docker-compose.prod.yml
├── .env.example
├── docs/
│   └── ARCHITECTURE.md
├── shared/                      # общие библиотеки (устанавливается как пакет)
│   ├── models/                  # SQLAlchemy модели + Pydantic схемы
│   ├── crypto/                  # клиент Vault, обёртки AES-GCM
│   ├── events/                  # контракты сообщений между сервисами
│   └── telemetry/               # logging, prometheus, tracing
├── services/
│   ├── bot/                     # aiogram 3.x
│   │   ├── handlers/            # /start /connect /portfolio /alerts ...
│   │   ├── keyboards/           # inline-кнопки
│   │   ├── middlewares/         # auth, throttling, i18n
│   │   └── main.py
│   ├── api/                     # FastAPI
│   │   ├── routers/             # users, accounts, portfolio, alerts, billing
│   │   ├── services/            # бизнес-логика
│   │   ├── deps.py              # зависимости/авторизация
│   │   └── main.py
│   ├── worker/                  # Playwright + Celery
│   │   ├── connectors/          # BrokerConnector (alfa_browser, alfa_api*)
│   │   ├── tasks.py             # refresh, connect, cleanup
│   │   └── browser_pool.py
│   ├── vault/                   # Encryption Vault (отдельный сервис)
│   │   ├── kms.py               # интеграция с KMS/HSM (или dev-провайдер)
│   │   ├── crypto.py            # AES-256-GCM, конверты (envelope encryption)
│   │   └── main.py
│   ├── ai/                      # AI Engine
│   │   ├── prompts/             # шаблоны + guardrails
│   │   ├── analysis.py          # «почему упал портфель»
│   │   └── risk_assistant.py
│   └── analytics/               # расчёт метрик (можно как либа в api)
│       └── metrics.py
├── migrations/                  # Alembic
├── deploy/
│   ├── prometheus/
│   ├── grafana/
│   └── nginx/
└── tests/
```

`alfa_api*` — заглушка-коннектор на будущее: если появится официальный API,
реализуется тот же интерфейс, а `alfa_browser` отключается.

---

## 3. Схема базы данных (PostgreSQL)

```sql
-- Пользователи (Telegram-идентичность)
CREATE TABLE users (
    id              BIGSERIAL PRIMARY KEY,
    tg_user_id      BIGINT UNIQUE NOT NULL,
    tg_username     TEXT,
    locale          TEXT DEFAULT 'ru',
    plan            TEXT NOT NULL DEFAULT 'free',     -- free | premium
    plan_expires_at TIMESTAMPTZ,
    created_at      TIMESTAMPTZ DEFAULT now(),
    is_blocked      BOOLEAN DEFAULT false
);

-- Подписки/биллинг
CREATE TABLE subscriptions (
    id          BIGSERIAL PRIMARY KEY,
    user_id     BIGINT REFERENCES users(id) ON DELETE CASCADE,
    plan        TEXT NOT NULL,
    status      TEXT NOT NULL,                        -- active | canceled | past_due
    provider    TEXT,                                 -- telegram_payments | yookassa
    period_start TIMESTAMPTZ,
    period_end   TIMESTAMPTZ,
    created_at  TIMESTAMPTZ DEFAULT now()
);

-- Подключённые брокерские аккаунты.
-- ВАЖНО: здесь НЕТ секретов. Только ссылка на зашифрованный blob во Vault.
CREATE TABLE broker_accounts (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         BIGINT REFERENCES users(id) ON DELETE CASCADE,
    broker          TEXT NOT NULL DEFAULT 'alfa',
    connector       TEXT NOT NULL DEFAULT 'alfa_browser',
    label           TEXT,                             -- «ИИС», «Брокерский»
    status          TEXT NOT NULL DEFAULT 'pending',  -- pending|active|expired|revoked|error
    vault_key_id    TEXT NOT NULL,                    -- идентификатор записи во Vault
    last_refresh_at TIMESTAMPTZ,
    last_error      TEXT,
    expires_at      TIMESTAMPTZ,                      -- авто-удаление неактивных
    created_at      TIMESTAMPTZ DEFAULT now()
);

-- Снимки портфеля (история стоимости)
CREATE TABLE portfolio_snapshots (
    id              BIGSERIAL PRIMARY KEY,
    account_id      UUID REFERENCES broker_accounts(id) ON DELETE CASCADE,
    captured_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    total_value     NUMERIC(20,2) NOT NULL,
    currency        TEXT NOT NULL DEFAULT 'RUB',
    cash            NUMERIC(20,2) DEFAULT 0,
    day_change_abs  NUMERIC(20,2),
    day_change_pct  NUMERIC(8,4),
    raw             JSONB                              -- нормализованный сырец
);
CREATE INDEX ix_snap_acc_time ON portfolio_snapshots(account_id, captured_at DESC);

-- Позиции на момент снимка
CREATE TABLE positions (
    id            BIGSERIAL PRIMARY KEY,
    snapshot_id   BIGINT REFERENCES portfolio_snapshots(id) ON DELETE CASCADE,
    ticker        TEXT NOT NULL,
    name          TEXT,
    sector        TEXT,
    quantity      NUMERIC(20,6) NOT NULL,
    avg_price     NUMERIC(20,4),
    last_price    NUMERIC(20,4),
    value         NUMERIC(20,2) NOT NULL,
    day_change_pct NUMERIC(8,4),
    weight_pct    NUMERIC(8,4)
);
CREATE INDEX ix_pos_snapshot ON positions(snapshot_id);

-- Настройки уведомлений
CREATE TABLE alert_settings (
    user_id           BIGINT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    mode              TEXT NOT NULL DEFAULT 'daily',  -- instant | hourly | daily
    portfolio_drop_pct NUMERIC(5,2) DEFAULT 3.0,
    asset_move_pct     NUMERIC(5,2) DEFAULT 7.0,
    dividends         BOOLEAN DEFAULT true,
    concentration     BOOLEAN DEFAULT true,
    news              BOOLEAN DEFAULT true,
    quiet_hours       INT4RANGE                       -- напр. [23,8)
);

-- Журнал отправленных уведомлений (дедупликация + история)
CREATE TABLE alerts_log (
    id          BIGSERIAL PRIMARY KEY,
    user_id     BIGINT REFERENCES users(id) ON DELETE CASCADE,
    account_id  UUID REFERENCES broker_accounts(id) ON DELETE SET NULL,
    type        TEXT NOT NULL,                         -- drop|asset_move|dividend|risk|news
    payload     JSONB,
    dedup_key   TEXT,
    sent_at     TIMESTAMPTZ DEFAULT now()
);
CREATE UNIQUE INDEX ux_alert_dedup ON alerts_log(user_id, dedup_key)
    WHERE dedup_key IS NOT NULL;

-- Аудит безопасности (immutable, append-only)
CREATE TABLE audit_log (
    id          BIGSERIAL PRIMARY KEY,
    actor       TEXT,                                  -- service name / user_id
    action      TEXT NOT NULL,                         -- vault.decrypt, account.connect ...
    account_id  UUID,
    ip          INET,
    meta        JSONB,
    created_at  TIMESTAMPTZ DEFAULT now()
);
```

**Хранилище ключей (Vault) — отдельная физическая БД/контейнер**, к которой
имеет доступ только сервис `vault`. Прикладные сервисы видят лишь `vault_key_id`.

---

## 4. API endpoints (FastAPI, internal)

Все вызовы — между сервисами (mTLS + service JWT). Публичного API наружу нет.

```
POST   /v1/users/upsert                 # регистрация/обновление из бота
GET    /v1/users/{tg_id}                # профиль

POST   /v1/accounts/connect/start       # старт connect-сессии → connect_token
POST   /v1/accounts/connect/complete    # worker отдаёт storage_state → vault
GET    /v1/accounts                     # список подключённых аккаунтов юзера
DELETE /v1/accounts/{id}                # отзыв (revoke + удаление из vault)

GET    /v1/portfolio/{account_id}       # последний снимок + метрики
GET    /v1/portfolio/{account_id}/history?range=30d
POST   /v1/portfolio/{account_id}/refresh   # форс-обновление (rate-limited)

GET    /v1/alerts/settings/{user_id}
PUT    /v1/alerts/settings/{user_id}
GET    /v1/alerts/history/{user_id}

POST   /v1/ai/explain                    # «почему упал портфель?»
POST   /v1/ai/risk                       # risk assistant

POST   /v1/billing/checkout              # создать оплату
POST   /v1/billing/webhook               # колбэк провайдера

# Vault service (отдельный, ещё более ограниченный доступ)
POST   /vault/v1/encrypt                 # {plaintext} → {key_id}
POST   /vault/v1/decrypt                 # {key_id} → {plaintext}  (аудируется!)
DELETE /vault/v1/keys/{key_id}
```

---

## 5. Аналитика (метрики)

Рассчитываются в `services/analytics/metrics.py` поверх снимков и позиций:

| Метрика | Формула / суть |
|---|---|
| Общая стоимость | Σ value позиций + cash |
| Дневное изменение | (value_t − value_{t-1}) / value_{t-1} |
| Доходность | TWR/MWR относительно базы вложений |
| Макс. просадка | max(peak − trough)/peak по истории снимков |
| Распределение активов | weight_pct по тикерам / секторам |
| Концентрационный риск | HHI = Σ(weight²); флаг если top-1 > 30% или сектор > 50% |
| Волатильность | σ дневных доходностей (rolling 30d), annualized |

Пример формулировки уведомления генерируется шаблоном (не AI):
```
Ваш портфель вырос на 1.8% (+24 300 ₽).
Основной вклад: Газпром +4.2%, Сбер +2.1%.
⚠️ Риск: 70% активов в одном секторе (Энергетика).
```

---

## 6. Модель безопасности

**Zero Trust + минимальные права + envelope encryption.**

### Шифрование сессий
- Алгоритм: **AES-256-GCM** (конфиденциальность + аутентичность).
- **Envelope encryption:**
  - DEK (data encryption key) генерируется на каждую запись.
  - DEK шифруется master-ключом (**KEK**), который живёт **только в KMS/HSM**
    (AWS KMS, GCP KMS, YC KMS, Vault Transit). В проде KEK **не покидает KMS**.
  - В БД vault хранится: `ciphertext, nonce, tag, encrypted_dek, key_id`.
- Dev-режим: KEK из env допускается **только локально**, отдельным провайдером.

### Изоляция Vault
- Vault — отдельный сервис, своя БД, своя сеть. К нему ходит **только Worker**
  (на decrypt при refresh) и API (на encrypt при connect / delete при revoke).
- Каждый `decrypt` пишется в `audit_log` с actor/account/ip/время.
- Расшифрованный `storage_state` живёт **только в памяти** задачи Worker и
  затирается после использования; на диск не пишется.

### Минимизация и Zero Trust
- Пароли/SMS **не принимаются и не логируются** — ввод только в браузере юзера.
- Сервисная аутентификация: mTLS между сервисами + короткоживущие service-JWT.
- Секреты — через KMS/Secrets Manager, не в образах и не в git.
- Сетевые политики: Worker не имеет доступа к app-БД напрямую; ходит через API.
- Логи проходят через PII-фильтр (маскирование токенов, cookie, номеров счетов).

### Жизненный цикл сессий
- `expires_at` на аккаунте; cron `cleanup_inactive` удаляет vault-записи и метит
  аккаунт `expired`, если нет refresh > N дней или истёк срок жизни cookie.
- `DELETE /accounts/{id}` → немедленный `vault.delete` + аудит.
- Юзер может в любой момент «Отключить аккаунт» → полное удаление секрета.

### Защита от утечек ПДн
- Шифрование at-rest (БД, бэкапы) и in-transit (TLS).
- Разделение данных: идентичность, секреты, аналитика — в разных хранилищах.
- Право на удаление (GDPR/152-ФЗ): каскадное стирание по `user_id`.
- Регулярные key-rotation процедуры (ротация KEK без перешифровки данных —
  свойство envelope-схемы).

### Threat model (кратко)
| Угроза | Контрмера |
|---|---|
| Утечка БД приложения | В ней нет секретов, только ciphertext-ссылки |
| Утечка Vault БД | DEK зашифрованы KEK в KMS → бесполезны без KMS |
| Компрометация Worker | Сессии только в RAM, short-lived; аудит decrypt |
| Инсайдер | Аудит-лог, разделение доступа, 4-eyes на vault-операции |
| Кража сессии у юзера | TTL, привязка, авто-revoke по аномалиям |
| MITM между сервисами | mTLS |

---

## 7. Система уведомлений

- Режимы: `instant | hourly | daily` (+ quiet hours).
- Пайплайн: snapshot → rules engine → dedup (`dedup_key`) → очередь → Bot.
- Правила (примеры): падение портфеля > X%, движение актива > Y%, дивиденды
  через N дней, концентрация > порога, важные новости по тикерам портфеля.
- Instant — событийно из refresh; hourly/daily — агрегируются Celery beat'ом.

---

## 8. AI-модуль (guardrails)

- Провайдер: **Anthropic Claude** (`claude-opus-4-8` для глубокого разбора,
  `claude-haiku-4-5` для дешёвых частых ответов).
- Вход: **только нормализованные метрики и рыночные факты**, не сырые секреты.
- Системный промпт жёстко ограничивает: «аналитическое объяснение, без рекомендаций
  купить/продать, без прогнозов цен, с дисклеймером».
- Сценарии:
  - `explain`: «Почему сегодня портфель упал?» → разбор вкладов позиций/секторов,
    привязка к новостям, объяснение простым языком.
  - `risk`: AI Risk Assistant — объясняет концентрацию/перекос/волатильность.
- Каждый ответ заканчивается дисклеймером: *«Это аналитическая информация, не
  индивидуальная инвестиционная рекомендация».*
- Guardrail-постфильтр режет фразы вида «советую купить/продай».

---

## 9. Монетизация (Freemium)

| | Free | Premium |
|---|---|---|
| Портфелей | 1 | несколько |
| Уведомления | базовые, с задержкой данных | расширенные, instant |
| AI-анализ | — | ✅ |
| История | 7 дней | полная |
| Отчёты | — | ✅ PDF/еженедельные |

Биллинг: Telegram Payments / ЮKassa. Лимиты enforced в API (`plan` + middleware).

---

## 10. План разработки MVP

**Фаза 0 — Юр./риски (неделя 0):** проверка официального API, ToS, согласия ПДн.

**Фаза 1 — Каркас (нед. 1–2):** docker-compose, БД+миграции, Vault (dev KMS),
сервисный auth, базовый бот `/start`, профиль, регистрация.

**Фаза 2 — Connect (нед. 3–4):** Browser Worker + Playwright, connect-flow,
шифрование storage_state, `/connect`, статусы аккаунта.

**Фаза 3 — Данные и аналитика (нед. 5–6):** refresh-задачи, снимки/позиции,
метрики, `/portfolio` с inline-кнопками.

**Фаза 4 — Уведомления (нед. 7):** rules engine, режимы, `/alerts`, `/settings`.

**Фаза 5 — AI (нед. 8):** explain + risk assistant с guardrails.

**Фаза 6 — Биллинг + Premium-гейты (нед. 9).**

**Фаза 7 — Прод-харднинг (нед. 10):** реальный KMS, mTLS, Prometheus/Grafana,
нагрузочное, pen-test, политика хранения, бэкапы.

MVP для первых платящих = Фазы 1–4 + базовый AI.

---

## 11. Риски и как их решать

| Риск | Влияние | Решение |
|---|---|---|
| Нарушение ToS брокера / блокировка | Высокое | Приоритет на офиц. API; заменяемый коннектор; юр. экспертиза |
| Утечка vault → доступ к счетам | Критическое | Envelope encryption + KMS/HSM, аудит, изоляция, ротация |
| Антибот/капча Альфы ломает Worker | Высокое | Юзер логинится сам; resilient-парсинг; алерты деградации |
| Хрупкий парсинг (UI меняется) | Среднее | Контрактные тесты на структуру, версионирование коннектора |
| Регуляторика 152-ФЗ/ЦБ | Высокое | Согласия, локализация БД, политика удаления, DPO |
| AI даёт «совет» → претензии | Среднее | Guardrails + постфильтр + дисклеймеры + логирование |
| Просрочка/ротация cookie | Среднее | Авто-детект expired, повторный connect, graceful UX |
| Стоимость LLM | Среднее | Haiku для частого, кэш ответов, лимиты по плану |
| Масштаб Playwright (RAM) | Среднее | Пул контекстов, очередь, автоскейл воркеров |
| Лавина уведомлений | Низкое | Dedup, агрегация, quiet hours, rate-limit |
```
