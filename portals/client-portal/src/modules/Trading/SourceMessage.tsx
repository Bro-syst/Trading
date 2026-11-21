import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { z } from 'zod'
import { apiClient } from '@/core/api/apiClient'
import { decodeApiResponse } from '@/core/api/errors'

const messageSchema = z.object({
  id: z.number().int().positive(),
  text: z.string(),
  date: z.string(),
  time: z.string().nullable(),
  author: z.string().nullable(),
  chat: z.string(),
  platform: z.string().nullable(),
})
function MessageBody({ id }: { id: number }) {
  const message = useQuery({
    queryKey: ['trading-message', id],
    staleTime: 0,
    refetchOnMount: 'always',
    queryFn: async ({ signal }) => {
      const response = await apiClient.get(`/api/client/v1/trading/messages/${id}`, { signal })
      return decodeApiResponse(response, (data) => {
        const result = messageSchema.parse(data)
        if (result.id !== id) throw new Error('Неверный источник')
        return result
      })
    },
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
