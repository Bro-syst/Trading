# OTC Desk

Платформа внебиржевой (OTC) торговли активами. Репозиторий — монорепо из трёх
независимо собираемых и разворачиваемых приложений:

| Каталог | Приложение | Стек | Локальный адрес |
| --- | --- | --- | --- |
| `backend/` | API, БД, безопасность, фоновые воркеры, операторские CLI | Python 3.12, FastAPI, SQLAlchemy 2 (async), Alembic, PostgreSQL | `http://127.0.0.1:8011` |
| `admin-portal/` | Внутренний портал администраторов | React 18, Vite 5, TypeScript, TanStack Query, Zod, Tailwind | `http://localhost:5173` |
| `client-portal/` | Портал клиентов | React 18, Vite 5, TypeScript, TanStack Query, Zod | `http://localhost:5174` |

Вспомогательные каталоги: `deployment/` (production Compose + nginx),
`qa/` (браузерная приёмка Playwright/Axe), `scripts/` (общий release-QA гейт),
`docs/` (общая архитектура, продукт, ADR, деплой).

## Что уже есть

Основа взята из шаблона Simple Portal (см. [ADR-0001](docs/adr/0001-template-baseline.md)):

- **Нет саморегистрации.** В режиме Trading единственный клиентский аккаунт
  (рабочее пространство сотрудников, миграция `0016_trading_workspace`) создаётся
  миграцией, а сотрудников в нём добавляет администратор в админ-портале
  (раздел «Сотрудники», `/staff`, `POST /api/admin/v1/staff`) или оператор через
  [`client_user_cli.py`](backend/docs/guides/client_user_cli.md).
  Администратор задаёт начальный пароль при создании; пользователь входит в
  клиентский портал по email и паролю. Забытый пароль восстанавливается
  по ссылке из письма (SMTP-воркер).
- **Два изолированных контура безопасности**: `admin_panel`
  (`/api/admin/v1/*`) и `client_panel` (`/api/client/v1/*`) — свои JWT-аудитории,
  cookie, CSRF и origin.
- **Клиентская модель**: `client_account` → несколько `client_user` с ролями
  `client_admin` / `client_user`; в Trading аккаунт ровно один, через
  админ-портал создаются пользователи с ролью `client_user`.
- Пароли, сброс пароля, cookie-сессии с ротацией refresh, idle/absolute TTL,
  TOTP 2FA для обоих контуров, управление сессиями, аудит безопасности,
  метрики Prometheus, структурные логи, fail-closed конфигурация для prod.

В `backend/` торговые модули (котировки, заявки, сделки, расчёты) не реализованы.
Торговые маршруты рабочего клиентского портала (`/api/client/v1/trading/…`)
обслуживает корневой FastAPI Trading (`fastapi_trading_routes.py`); см.
[TRADING.md](TRADING.md) и [матрицу маршрутов](МАТРИЦА-ТОРГОВЫХ-МАРШРУТОВ.md). Роли и правила доступа описаны в
[обзоре продукта](docs/product/otc-desk-overview.md).

## Локальный запуск

Нужны Python 3.12, Poetry, Node.js 22, PostgreSQL.

Бэкенд:

```bash
cd backend
cp .env.example .env            # поправить OTC_DATABASE_URL под локальный PostgreSQL
poetry install
OTC_MIGRATION_ENVIRONMENT=dev poetry run alembic upgrade head
export OTC_OPERATOR_ACTOR_REF=operator:local-admin
poetry run python scripts/platform_admin_cli.py create --env dev --email admin@example.test
poetry run uvicorn --app-dir src app.main:app --reload --host 127.0.0.1 --port 8011
```

CLI спрашивает пароль через скрытый TTY. Пароль никогда не передаётся в argv;
для автоматизации — только `--password-stdin` из секрет-менеджера.

Админ-портал:

```bash
cd admin-portal
npm ci
npm run dev
```

Клиентский портал:

```bash
cd client-portal
cp .env.example .env
npm ci
npm run dev
```

Сценарий проверки: войти в админку → «Сотрудники» → добавить пользователя с
начальным паролем → войти этим пользователем в клиентский портал.

## Проверки качества

| Что | Команда |
| --- | --- |
| Бэкенд: pytest + coverage, ruff, mypy, lock, alembic head | `cd backend && bash scripts/final_gate.sh` |
| Портал: lint, тесты, сборка | `npm run lint && npm test && npm run build` в `admin-portal/` или `client-portal/` |
| Полный release-гейт (типы, coverage, миграции, Docker-образы, браузерная приёмка) | `bash scripts/release_qa.sh` — см. [release-qa.md](docs/development/release-qa.md) |

PostgreSQL-тесты бэкенда создают и удаляют временные базы на сервере из
`OTC_DATABASE_URL`.

## Документация

Начинать с [docs/README.md](docs/README.md) — карта всей документации.
Правила разработки: [engineering-standards.md](docs/development/engineering-standards.md),
бэкенд — [backend/docs/START_HERE.md](backend/docs/START_HERE.md).
Что осталось до production — [production-backlog.md](docs/development/production-backlog.md).
