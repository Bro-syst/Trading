import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { fetchSourceMessage } from '../api/tradingApi'

function MessageBody({ id }: { id: number }) {
  const message = useQuery({
    queryKey: ['trading-message', id],
    staleTime: 0,
    refetchOnMount: 'always',
    queryFn: ({ signal }) => fetchSourceMessage(id, signal),
  })
  if (message.isFetching) return <p role="status">Загружаем исходное сообщение…</p>
  if (message.isError)
    return (
      <div role="alert">
        <p>Не удалось открыть исходное сообщение. Оно может быть недоступно или изменено; проверьте источник.</p>
        <button
          type="button"
          className="secondary"
          onClick={() => {
            void message.refetch()
          }}
        >
          Повторить загрузку сообщения
        </button>
      </div>
    )
  if (!message.data) return null
  const item = message.data
  return (
    <section aria-label="Исходное сообщение">
      <p>
        Чат: {item.chat} ·{' '}
        {item.platform === 'telegram' ? 'Telegram' : item.platform === 'whatsapp' ? 'WhatsApp' : 'Мессенджер не указан'}
      </p>
      <p>
        Дата: {item.date} · Время: {item.time || 'не указано'} · Автор: {item.author || 'не указан'}
      </p>
      <p className="trading-text">{item.text || 'Текст не указан'}</p>
    </section>
  )
}
export function SourceMessage({ id }: { id: unknown }) {
  const [open, setOpen] = useState(false)
  if (typeof id !== 'number' || !Number.isSafeInteger(id) || id <= 0) return null
  return (
    <div>
      <button type="button" className="secondary" aria-expanded={open} onClick={() => setOpen((value) => !value)}>
        {open ? 'Закрыть исходное сообщение' : 'Открыть исходное сообщение'}
      </button>
      {open && <MessageBody id={id} />}
    </div>
  )
}
