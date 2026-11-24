import { projectApiError, safeErrorMessage } from '@/core/api/errors'
import type { MessageKey } from '@/core/i18n/i18nContext'
const messages = {
  ru: {
    unauthorized: 'Войдите снова; повторите действие только после сверки.',
    csrf_invalid: 'Проверка CSRF не пройдена; обновите сессию и сохраните ввод.',
    origin_invalid: 'Источник запроса не разрешён; проверьте адрес портала.',
    forbidden: 'Нет доступа к этому действию.',
    snapshot_stale: 'Снимок устарел; сформируйте новый предпросмотр.',
    revision_conflict: 'Данные изменились; перечитайте факты и проверьте решение.',
    operation_blocked: 'Операция заблокирована; проверьте факты и ограничения.',
    operation_paused: 'Операция приостановлена; требуется сверка.',
    storage_unavailable: 'Хранилище временно недоступно; исход запроса может быть неизвестен.',
    telegram_unavailable: 'Доставка Telegram временно недоступна; исход запроса может быть неизвестен.',
    rate_limited: 'Достигнут предел клиентского API; исход запроса не определён.',
  },
  en: {
    unauthorized: 'Sign in again; check the state before acting again.',
    csrf_invalid: 'CSRF validation failed; refresh the session and retain your input.',
    origin_invalid: 'The request origin is not allowed; check the portal address.',
    forbidden: 'This action is not permitted.',
    snapshot_stale: 'The snapshot is stale; create a new preview.',
    revision_conflict: 'Facts changed; refresh and review the decision.',
    operation_blocked: 'The operation is blocked; check the facts and restrictions.',
    operation_paused: 'The operation is paused; reconciliation is required.',
    storage_unavailable: 'Storage is temporarily unavailable; the request outcome may be unknown.',
    telegram_unavailable: 'Telegram delivery is temporarily unavailable; the request outcome may be unknown.',
    rate_limited: 'The client API rate limit was reached; the request outcome is unknown.',
  },
} as const
export function deliveryErrorMessage(cause: unknown, locale: 'ru' | 'en', translate?: (key: MessageKey) => string) {
  const error = projectApiError(cause)
  const code = error.code === 'unauthorized' || error.status === 401 ? 'unauthorized' : error.code
  if (code && Object.prototype.hasOwnProperty.call(messages[locale], code))
    return (messages[locale] as Record<string, string>)[code]
  return safeErrorMessage(error, 'general', translate)
}
