import { deliveryErrorMessage } from './telegramDeliveryError'
test.each([
  [401, 'unauthorized', 'Войдите снова', 'Sign in again'],
  [403, 'csrf_invalid', 'CSRF', 'CSRF'],
  [403, 'origin_invalid', 'Источник запроса', 'origin'],
  [403, 'forbidden', 'Нет доступа', 'not permitted'],
  [409, 'snapshot_stale', 'Снимок устарел', 'snapshot is stale'],
  [409, 'revision_conflict', 'Данные изменились', 'Facts changed'],
  [409, 'operation_blocked', 'заблокирована', 'blocked'],
  [423, 'operation_paused', 'приостановлена', 'paused'],
  [503, 'storage_unavailable', 'Хранилище', 'Storage'],
  [503, 'telegram_unavailable', 'Telegram', 'Telegram'],
  [429, 'rate_limited', 'предел', 'rate limit'],
])('localizes safe delivery error %s %s', (status, code, ru, en) => {
  const error = { status, code, kind: status === 403 ? 'forbidden' : 'conflict', message: 'SECRET_RAW' }
  expect(deliveryErrorMessage(error, 'ru')).toContain(ru)
  expect(deliveryErrorMessage(error, 'en')).toContain(en)
  expect(deliveryErrorMessage(error, 'en')).not.toContain('SECRET_RAW')
})
test('unknown errors use the existing safe fallback', () => {
  expect(deliveryErrorMessage({ kind: 'network', message: 'SECRET_RAW' }, 'en')).not.toContain('SECRET_RAW')
})
