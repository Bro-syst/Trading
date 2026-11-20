# Параллельный запуск порталов Trading

[План интеграции авторизации](ПЛАН-ИНТЕГРАЦИИ-АВТОРИЗАЦИИ.md) описывает следующий этап и приёмку торговых маршрутов.

[Единое рабочее пространство](ЕДИНОЕ-РАБОЧЕЕ-ПРОСТРАНСТВО.md) описывает последующую адаптацию управления сотрудниками для Trading.

## Единый FastAPI и чистая PostgreSQL

Этот режим обслуживает старый кабинет и оба React-портала одним сервером. Торговые таблицы находятся в `public`, пользователи и сессии — в `auth`. Каждый набор схем имеет свою историю миграций. Для этого запуска используется Python 3.12 и окружение, установленное из `portals/backend/poetry.lock`.

Создайте новую пустую локальную БД. В командах ниже используются адреса стенда на портах 18814–18816. Задайте ключи JWT, TOTP, доставки паролей и идемпотентности в закрытом файле `portals/backend/.env` согласно [примеру](backend/.env.example). Затем из корня Trading:

```sh
(cd portals/backend && poetry env use python3.12 && poetry install)
portal_python=$(cd portals/backend && poetry env info --executable)
export DATABASE_URL='postgresql+asyncpg://trading_local@127.0.0.1:5432/trading_integrated'
export OTC_DATABASE_URL="$DATABASE_URL"
export OTC_DATABASE_SCHEMA=auth
export OTC_ADMIN_PANEL_FRONTEND_ORIGIN=http://localhost:18815
export OTC_CLIENT_PANEL_FRONTEND_ORIGIN=http://localhost:18816
export OTC_CORS_ALLOWED_ORIGINS=http://localhost:18815,http://localhost:18816

"$portal_python" -m platform_pg_migrate
(cd portals/backend && OTC_MIGRATION_ENVIRONMENT=dev "$portal_python" -m alembic upgrade head)
(cd portals/backend && OTC_OPERATOR_ACTOR_REF=operator:local-admin "$portal_python" \
  scripts/platform_admin_cli.py create --env dev --email admin@example.test)

mkdir -p .local-data/integrated/legacy-auth .local-data/integrated/files
"$portal_python" web.py --root "$PWD/.local-data/integrated/legacy-auth" --setup-password
"$portal_python" fastapi_search.py --root "$PWD/.local-data/integrated/legacy-auth" \
  --source-root "$PWD/.local-data/integrated/files" --postgres-chats --portal-auth --port 18814
```

Первичная настройка паролей нужна только при создании экземпляра. CLI требует, чтобы обе строки подключения указывали на одну БД и `OTC_DATABASE_SCHEMA=auth`. Startup проверяет версии обеих схем. Торговые соединения настраивайте с `public` в качестве текущей схемы.

Из корня Trading в отдельных терминалах:

```sh
cd portals/admin-portal
npm ci
OTC_ADMIN_DEV_API_TARGET=http://127.0.0.1:18814 OTC_ADMIN_DEV_PORTAL_ORIGIN=http://localhost:18815 \
  npm run dev -- --host localhost --port 18815 --strictPort
```

```sh
cd portals/client-portal
npm ci
OTC_CLIENT_DEV_API_TARGET=http://127.0.0.1:18814 OTC_CLIENT_DEV_PORTAL_ORIGIN=http://localhost:18816 \
  npm run dev -- --host localhost --port 18816 --strictPort
```

| Интерфейс | URL |
| --- | --- |
| Действующий кабинет | http://127.0.0.1:18814 |
| React-админка | http://localhost:18815 |
| Рабочий React-кабинет | http://localhost:18816 |

У React-админки есть только административный префикс `/api/admin/v1/`. Рабочий портал использует `/api/client/v1/`, в том числе торговый префикс `/api/client/v1/trading/`. Для React в Nginx проксируйте разрешённый префикс каждого сайта на общий loopback. Для торговых запросов передавайте `Host` со значением `127.0.0.1:<порт FastAPI>` и сохраняйте фактические заголовки `Origin` и `Referer`. Настройки `OTC_*_FRONTEND_ORIGIN` должны указывать на реальные HTTPS-адреса порталов. Действующий кабинет, агентский API и публичные файловые ссылки обслуживаются по своим прежним правилам. Открытие всех путей FastAPI на каждом React-хосте не требуется.

Для нового экземпляра резервная копия содержит обе схемы и зарегистрированные файлы. На время копирования останавливайте писателей, включая почтовый воркер. Восстанавливайте в отдельную пустую БД и новый каталог файлов. Храните ключи шифрования авторизации отдельно с ограниченным доступом: ключи нужны для прежнего TOTP. Восстановление отзывает сессии и опубликованные ссылки, поэтому вход выполняется повторно.

Локальный откат — остановить объединённый FastAPI, вернуть React API target на прежнюю службу и запустить действующий кабинет с прежними конфигурацией и базой. [Матрица торговых маршрутов](МАТРИЦА-ТОРГОВЫХ-МАРШРУТОВ.md).

## Первоначальный перенос из otc-n

1. Перенести из `otc-n` обе сборки React, сервер управления доступом, его миграции Alembic, документацию и тесты одним изолированным каталогом. Сохранить контракты серверных маршрутов и структуру шаблона.
2. Выделить отдельную локальную БД авторизации и три порта. Проверить чистое применение миграций и создание начального администратора. Старый кабинет Trading продолжает обслуживаться своим FastAPI, своей БД и своими файлами.
3. Запустить одновременно старый кабинет, React-админку и React-клиент. Проверить сборку обеих SPA, реальные операции с пользователем, TOTP и разделение контуров. Покрытие изменённого контура должно быть не ниже 90%; результаты штатных тестов шаблона и живой проверки фиксируются отдельно.
4. Сохранить инструкцию запуска и отката. Перенос карточек, предложений, файлов и очереди начнётся отдельным этапом после приёмки. До подключения торговых данных требуется определить, какие записи видит каждая роль и как аккаунт портала связан с данными Trading.

## Состав переноса

Каталог перенесён из локального рабочего дерева `otc-n`. У исходного дерева на момент переноса не было коммита. Структура обоих приложений, серверные модули, зависимости, миграции и тесты сохранены. В Vite админки прокси ограничен префиксом `/api/admin/v1`. Настройки Trading приведены в этом файле; локальные настройки и зависимости создаются заново.

## Как устроено

| Компонент | Локальный адрес | Хранилище |
| --- | --- | --- |
| Действующий кабинет Trading | http://127.0.0.1:18766 | Своя PostgreSQL и каталог файлов |
| API новых порталов | http://127.0.0.1:18811 | Отдельная PostgreSQL `trading_staff` |
| React-админка | http://localhost:18812 | Запросы к `/api/admin/v1` |
| React-клиент | http://localhost:18813 | Запросы к `/api/client/v1` |

Два React-приложения используют общую службу управления доступом с раздельными cookie, сессиями и CSRF. Действующий кабинет обслуживает свою сессию отдельно. Служба доступа не подключается к базе Trading. Nginx и образы из каталога `deployment` — образцы исходного проекта. Для эксплуатации понадобится конфигурация адресов Trading, разделение API по хостам, HTTPS, собственные ключи, резервирование БД авторизации и проверка доставки писем. Локальные прокси Vite предназначены для loopback.

## Запуск

Нужны Python 3.12, Poetry, Node.js 22 и PostgreSQL. Старый кабинет запускается по [инструкции Trading](../DevOps/README.md#локальный-кабинет-postgresql). Из корня проекта:

```sh
cd portals/backend
poetry env use python3.12
poetry install
cp -n .env.example .env
```

Создайте пустую базу `trading_staff` с отдельной ролью и укажите её URL как `OTC_DATABASE_URL` в `portals/backend/.env`. В том же файле задайте `OTC_ADMIN_PANEL_FRONTEND_ORIGIN=http://localhost:18812`, `OTC_CLIENT_PANEL_FRONTEND_ORIGIN=http://localhost:18813`, `OTC_CORS_ALLOWED_ORIGINS=http://localhost:18812,http://localhost:18813` и уникальные значения для ключей из примера. Затем из `portals/backend`:

```sh
OTC_MIGRATION_ENVIRONMENT=dev poetry run alembic upgrade head
OTC_OPERATOR_ACTOR_REF=operator:local-admin poetry run python scripts/platform_admin_cli.py create --env dev --email admin@example.test
poetry run uvicorn --app-dir src app.main:app --host 127.0.0.1 --port 18811
```

Пароль вводится в скрытом приглашении. В отдельных терминалах, из корня Trading:

```sh
cd portals/admin-portal
npm ci
OTC_ADMIN_DEV_API_TARGET=http://127.0.0.1:18811 OTC_ADMIN_DEV_PORTAL_ORIGIN=http://localhost:18812 npm run dev -- --host localhost --port 18812 --strictPort
```

```sh
cd portals/client-portal
npm ci
OTC_CLIENT_DEV_API_TARGET=http://127.0.0.1:18811 OTC_CLIENT_DEV_PORTAL_ORIGIN=http://localhost:18813 npm run dev -- --host localhost --port 18813 --strictPort
```

Войдите в админку, откройте «Сотрудники» и добавьте тестового пользователя с начальным паролем. Проверьте вход в клиентский портал, подключение TOTP, выход, повторный вход с кодом и отзыв доступа. SMTP-воркер нужен для сценариев доставки писем; создание с начальным паролем и TOTP работают без него. Откат первого этапа — остановить два процесса Vite и службу новых порталов. Кабинет Trading продолжит работать.

Команды тестов, покрытия и сборки перенесены из [исходной инструкции](README.md#проверки-качества). PostgreSQL-тестам нужна роль с правом создавать временные базы. Запускайте серверный набор в чистой копии без `portals/backend/.env`, передав только тестовый `OTC_DATABASE_URL` в окружении. Тесты используют стандартные Origin шаблона 5173 и 5174 и проверяют значения настроек по умолчанию. Браузерный набор `qa` использует подмену API, поэтому его результат дополняется живой проверкой.

## Результат первоначального переноса из otc-n

- Действующий кабинет, React-админка и React-клиент открылись в трёх вкладках Chromium. В админке создан синтетический клиент. В клиентском портале проверены вход, включение аутентификатора, выход и повторный вход с TOTP. Сессия админки осталась активной.
- Через реальные HTTP-маршруты и отдельную PostgreSQL проверены защита записи CSRF, обязательность TOTP после его включения и отзыв клиентской сессии администратором. После отзыва клиентский профиль вернул `401`; админка и действующий кабинет остались доступны.
- Миграции применились на пустой базе до `0015_session_lifecycle`. Серверный набор прошёл 795 тестов с покрытием 92,57%. Админка прошла 375 тестов, покрытие строк 95,68%, ветвей 90,55%. Клиентский портал прошёл 111 тестов, покрытие строк 98,75%, ветвей 95,34%. Обе сборки и линтеры прошли. Перенесённые браузерные тесты с подменённым API прошли 5 из 5.
- Удалённая публикация, эксплуатационное HTTPS-развёртывание и доставка писем остаются отдельными проверками. Торговые сценарии обслуживает действующий кабинет.
