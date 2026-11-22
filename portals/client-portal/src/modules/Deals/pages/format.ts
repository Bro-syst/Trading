// Short forms for the deal pages: no raw ISO stamps, no lowercase platform codes.
export function platformLabel(platform: string | null | undefined) {
  if (!platform) return ''
  const known: Record<string, string> = { telegram: 'Telegram', whatsapp: 'WhatsApp' }
  return known[platform] ?? platform
}
// «2026-11-22» -> «22.11.2026»; anything else is shown as it came.
export function formatDay(value: string) {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value)
  return match ? `${match[3]}.${match[2]}.${match[1]}` : value
}
// A timestamp as a short local date and time; an unreadable value is shown as it came.
export function formatStamp(value: string) {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString('ru-RU', { dateStyle: 'short', timeStyle: 'short' })
}
export const statusLabels: Record<string, string> = {
  created: 'Создана',
  under_review: 'На рассмотрении',
  in_progress: 'На исполнении',
  paid: 'Оплачена',
  completed: 'Завершена',
  cancelled: 'Отменена',
}
