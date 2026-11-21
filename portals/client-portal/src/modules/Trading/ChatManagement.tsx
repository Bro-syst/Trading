import { useEffect, useRef, useState } from 'react'
import { z } from 'zod'
import { apiClient } from '@/core/api/apiClient'
import { decodeApiResponse } from '@/core/api/errors'
import { chatManagementKey } from './storageKeys'

const chatSchema = z.object({
  id: z.number().int().positive(),
  name: z.string(),
  recipient: z.boolean(),
  hidden: z.boolean(),
  platform: z.string().nullable(),
})
const directorySchema = z.object({ chats: z.array(chatSchema) })
type Chat = z.infer<typeof chatSchema>
const operationSchema = z.discriminatedUnion('kind', [
  z.object({ kind: z.literal('create'), name: z.string().min(1), platform: z.enum(['telegram', 'whatsapp']) }),
  z.object({
    kind: z.literal('recipient'),
    chat_id: z.number().int().positive(),
    enabled: z.boolean(),
    reason: z.string().min(1),
  }),
  z.object({
    kind: z.literal('platform'),
    chat_id: z.number().int().positive(),
    platform: z.enum(['telegram', 'whatsapp']),
    reason: z.string().min(1),
  }),
  z.object({
    kind: z.literal('visibility'),
    chat_id: z.number().int().positive(),
    hidden: z.boolean(),
    reason: z.string().min(1),
  }),
])
type Operation = z.infer<typeof operationSchema>
const pendingSchema = z.object({ date: z.string(), operation: operationSchema })
const inFlight = new Set<string>()
const platformName = (value: string | null) =>
  value === 'telegram' ? 'Telegram' : value === 'whatsapp' ? 'WhatsApp' : 'не указан'
function describe(op: Operation) {
  if (op.kind === 'create') return `Создание чата «${op.name}», ${platformName(op.platform)}`
  if (op.kind === 'recipient') return `Роль получателя чата ${op.chat_id}: ${op.enabled ? 'назначить' : 'снять'}`
  if (op.kind === 'platform') return `Мессенджер чата ${op.chat_id}: ${platformName(op.platform)}`
  return `Видимость чата ${op.chat_id}: ${op.hidden ? 'скрыть' : 'показать'}`
}
export function ChatManagement({ owner, date, onUpdated }: { owner: string; date: string; onUpdated: () => void }) {
  const key = chatManagementKey(owner)
  const [raw, setRaw] = useState(() => sessionStorage.getItem(key))
  const [directory, setDirectory] = useState<Chat[] | null>(null)
  const [name, setName] = useState('')
  const [platform, setPlatform] = useState<'telegram' | 'whatsapp' | ''>('')
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [compared, setCompared] = useState(false)
  const [, updateFlight] = useState(0)
  const alive = useRef(true)
  const lock = useRef(false)
  useEffect(() => {
    alive.current = true
    return () => {
      alive.current = false
    }
  }, [])
  useEffect(() => {
    const changed = (event: Event) => {
      if ((event as CustomEvent).detail === key) updateFlight((value) => value + 1)
    }
    window.addEventListener('trading-chat-flight', changed)
    return () => window.removeEventListener('trading-chat-flight', changed)
  }, [key])
  let pending: z.infer<typeof pendingSchema> | null = null
  try {
    pending = raw ? pendingSchema.parse(JSON.parse(raw)) : null
  } catch {
    pending = null
  }
  const load = async () => {
    if (lock.current || inFlight.has(key)) return
    lock.current = true
    setBusy(true)
    setMessage('')
    try {
      const response = await apiClient.get('/api/client/v1/trading/chat-directory')
      const chats = decodeApiResponse(response, (data) => directorySchema.parse(data).chats)
      if (!alive.current) return
      setDirectory(chats)
      setCompared(!!raw)
      onUpdated()
    } catch {
      if (alive.current) {
        setCompared(false)
        setMessage('Не удалось загрузить каталог для сверки. Повторите чтение.')
      }
    } finally {
      lock.current = false
      if (alive.current) setBusy(false)
    }
  }
  // The parent remounts this component when the owner changes.
  useEffect(() => {
    void load()
    // Mount-only on purpose: loading again on every change of `load` would repeat the request.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])
  const write = async (operation: Operation) => {
    if (lock.current || inFlight.has(key) || sessionStorage.getItem(key) || !date) return
    if (operation.kind === 'create' && directory?.some((chat) => chat.name === operation.name)) {
      setMessage('Чат с таким названием уже есть. Если он скрыт, сначала покажите его.')
      return
    }
    const payload = { date, operation }
    const encoded = JSON.stringify(payload)
    sessionStorage.setItem(key, encoded)
    setRaw(encoded)
    setCompared(false)
    setMessage('')
    lock.current = true
    inFlight.add(key)
    setBusy(true)
    const { kind, ...body } = operation
    const path =
      kind === 'create'
        ? 'chat'
        : kind === 'recipient'
          ? 'recipient'
          : kind === 'platform'
            ? 'chat-platform'
            : 'chat-visibility'
    try {
      await apiClient.post(`/api/client/v1/trading/${path}`, body, { skipAuthRefresh: true })
      if (alive.current) setMessage('Запрос завершён. Сверьте каталог перед следующим изменением.')
    } catch {
      if (alive.current) setMessage('Результат не подтверждён. Не повторяйте запрос до сверки каталога.')
    } finally {
      inFlight.delete(key)
      lock.current = false
      window.dispatchEvent(new CustomEvent('trading-chat-flight', { detail: key }))
      if (alive.current) setBusy(false)
    }
  }
  const finish = () => {
    if (!pending || !compared || busy || inFlight.has(key)) return
    sessionStorage.removeItem(key)
    setRaw(null)
    setCompared(false)
    setName('')
    setPlatform('')
    setMessage('')
    onUpdated()
  }
  const disabled = busy || !!raw || !directory || !date
  return (
    <section className="chat-manage">
      <div className="eyebrow">Передачи</div>
      <h3>Управление чатами</h3>
      <p>Скрытие и снятие роли не удаляют историю. Создание чата не назначает получателя.</p>
      {raw && (
        <section role="status">
          <p>
            {pending
              ? `Незавершённая операция: ${describe(pending.operation)} (дата очереди ${pending.date}).`
              : 'Сведения о попытке повреждены; требуется сверка каталога.'}
          </p>
          <p>Сравните намерение с текущими данными. Запрос не повторяется автоматически.</p>
        </section>
      )}
      {message && <p role="alert">{message}</p>}
      <button
        type="button"
        disabled={busy || inFlight.has(key)}
        onClick={() => {
          void load()
        }}
      >
        {raw ? 'Сверить каталог чатов' : 'Обновить каталог чатов'}
      </button>
      {raw && pending && compared && (
        <button type="button" disabled={busy || inFlight.has(key)} onClick={finish}>
          Сверил каталог и продолжить
        </button>
      )}
      {directory && (
        <ul>
          {directory.map((chat) => (
            <li key={chat.id} className="chat-manage-row">
              <span className="chat-row-info">
                <strong>{chat.name}</strong> · {platformName(chat.platform)} ·{' '}
                {chat.recipient ? 'получатель' : 'не получатель'} · {chat.hidden ? 'скрыт' : 'видим'}
              </span>
              <label>
                Мессенджер {chat.name}
                <select
                  value={chat.platform === 'telegram' || chat.platform === 'whatsapp' ? chat.platform : ''}
                  disabled={disabled}
                  onChange={(event) => {
                    const value = event.target.value
                    if (value === 'telegram' || value === 'whatsapp')
                      void write({
                        kind: 'platform',
                        chat_id: chat.id,
                        platform: value,
                        reason: 'Уточнение пользователя в интерфейсе',
                      })
                  }}
                >
                  <option value="" disabled>
                    Не указан
                  </option>
                  <option value="telegram">Telegram</option>
                  <option value="whatsapp">WhatsApp</option>
                </select>
              </label>
              <span className="chat-row-actions">
                <button
                  type="button"
                  disabled={disabled}
                  onClick={() => {
                    void write({
                      kind: 'recipient',
                      chat_id: chat.id,
                      enabled: !chat.recipient,
                      reason: 'Решение пользователя в интерфейсе',
                    })
                  }}
                >
                  {chat.recipient ? `Снять получателя: ${chat.name}` : `Назначить получателя: ${chat.name}`}
                </button>
                <button
                  type="button"
                  disabled={disabled}
                  onClick={() => {
                    void write({
                      kind: 'visibility',
                      chat_id: chat.id,
                      hidden: !chat.hidden,
                      reason: 'Решение пользователя в интерфейсе',
                    })
                  }}
                >
                  {chat.hidden ? `Показать чат: ${chat.name}` : `Скрыть чат: ${chat.name}`}
                </button>
              </span>
            </li>
          ))}
        </ul>
      )}
      <div className="chat-create">
        <label>
          Название нового чата
          <input value={name} disabled={disabled} onChange={(event) => setName(event.target.value)} />
        </label>
        <label>
          Мессенджер нового чата
          <select
            value={platform}
            disabled={disabled}
            onChange={(event) => {
              const value = event.target.value
              setPlatform(value === 'telegram' || value === 'whatsapp' ? value : '')
            }}
          >
            <option value="">Выберите</option>
            <option value="telegram">Telegram</option>
            <option value="whatsapp">WhatsApp</option>
          </select>
        </label>
        <button
          type="button"
          disabled={disabled || !name.trim() || !platform}
          onClick={() => {
            if (platform) void write({ kind: 'create', name: name.trim(), platform })
          }}
        >
          Добавить чат
        </button>
      </div>
    </section>
  )
}
