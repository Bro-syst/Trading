# Документация OTC Desk

## Продукт и решения

- [Обзор продукта, роли, жизненный цикл доступа](product/otc-desk-overview.md)
- [Требования к клиентскому порталу](product/client-portal-requirements.md)
- ADR (архитектурные решения):
  - [0001 — основа проекта: шаблон Simple Portal](adr/0001-template-baseline.md)
  - [0002 — доступ администратора в клиентский портал](adr/0002-admin-access-to-client-portal.md) (`proposed`)

Новое значимое решение — новый файл `adr/NNNN-<slug>.md` со статусом,
контекстом, вариантами и последствиями.

- [Спецификации (ТЗ)](specs/README.md) — реестр ТЗ на фичи

## Требования к разработке и ТЗ

| Уровень | Требования к разработке | Требования к ТЗ | Чек-лист ревью |
| --- | --- | --- | --- |
| Весь проект | [engineering-standards](development/engineering-standards.md) | [tz-writing-rules](development/tz-writing-rules.md) (фичи на несколько приложений) | — |
| Бэкенд | [development-standards](../backend/docs/architecture/development-standards.md), [production-code-checklist](../backend/docs/architecture/production-code-checklist.md) | [tz-writing-rules](../backend/docs/architecture/tz-writing-rules.md) | [architecture-review-checklist](../backend/docs/architecture/architecture-review-checklist.md) |
| Админ-портал | [development-guide](../admin-portal/docs/architecture/development-guide.md) | [tz-writing-rules](../admin-portal/docs/architecture/tz-writing-rules.md) | [architecture-review-checklist](../admin-portal/docs/architecture/architecture-review-checklist.md) |
| Клиентский портал | [development-guide](../client-portal/docs/architecture/development-guide.md) | [tz-writing-rules](../client-portal/docs/architecture/tz-writing-rules.md) | [architecture-review-checklist](../client-portal/docs/architecture/architecture-review-checklist.md) |

## Архитектура

- [Контуры приложений и границы](architecture/portal-contours.md) — читать первым
- Бэкенд: [START_HERE](../backend/docs/START_HERE.md) →
  [architecture/README](../backend/docs/architecture/README.md)
  (модули, UoW, безопасность, API-контракты, тесты, правила ТЗ)
- Админ-портал: [admin-portal/docs/architecture](../admin-portal/docs/architecture/README.md)
- Клиентский портал: [client-portal/docs/architecture](../client-portal/docs/architecture/README.md)
- API: [индекс контрактов](../backend/docs/api/target_api_contract_index.md)

## Разработка

- [Инженерные стандарты](development/engineering-standards.md)
- [Правила работы AI-агентов с бэкендом](../backend/docs/architecture/agent-development-rules.md)
- [Локальный runbook бэкенда](../backend/docs/development/local_runbook.md)
- [Release QA гейт](development/release-qa.md)
- [Production backlog](development/production-backlog.md)

## Эксплуатация

- [Production-деплой](deployment/production-deployment.md)
- Операторские гайды: [Platform Admin CLI](../backend/docs/guides/platform_admin_cli.md),
  [Client User CLI](../backend/docs/guides/client_user_cli.md),
  [доставка паролей](../backend/docs/guides/password_delivery_operations.md),
  [retention сессий](../backend/docs/guides/auth_session_retention_operations.md),
  [ротация ключа TOTP](../backend/docs/guides/totp_secret_key_rotation.md)

## История

- [Приёмка шаблона R1–R7](history/template-acceptance/WORKLOG.md) — только
  для справки; относится к исходному шаблону, не к OTC Desk.
