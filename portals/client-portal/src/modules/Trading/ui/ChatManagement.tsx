import { useEffect, useRef, useState } from 'react'
import { z } from 'zod'
import {
  announcePersisted,
  removePersisted,
  setPersisted,
  usePersistedChanges,
  usePersistedValue,
} from '../model/persistedState'
import { chatManagementKey } from '../model/storageKeys'
import { fetchChatDirectory, postChatOperation, type ChatDirectoryEntry } from '../api/tradingTransferApi'
import { IconButton } from './IconButton'

type Chat = ChatDirectoryEntry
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
  const raw = usePersistedValue(key)
  // The in-flight set is not part of the stored value: render again when a request of this key ends.
  usePersistedChanges(key)
  const [directory, setDirectory] = useState<Chat[] | null>(null)
  const [name, setName] = useState('')
  const [platform, setPlatform] = useState<'telegram' | 'whatsapp' | ''>('')
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [messageOk, setMessageOk] = useState(false)
  const [compared, setCompared] = useState(false)
  const alive = useRef(true)
  const lock = useRef(false)
  useEffect(() => {
    alive.current = true
    return () => {
      alive.current = false
    }
  }, [])
  let pending: z.infer<typeof pendingSchema> | null = null
  try {
    pending = raw ? pendingSchema.parse(JSON.parse(raw)) : null
  } catch {
    pending = null
  }
  const load = async (afterWrite = false) => {
    if (lock.current || inFlight.has(key)) return
    lock.current = true
    setBusy(true)
    if (!afterWrite) {
      setMessage('')
      setMessageOk(false)
    }
    try {
      const chats = await fetchChatDirectory()
      if (!alive.current) return
      setDirectory(chats)
      // After a confirmed write the intent record exists even though this render still holds the old value.
      setCompared(afterWrite || !!raw)
      onUpdated()
    } catch {
      if (alive.current) {
        setCompared(false)
        setMessageOk(false)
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
    setPersisted(key, JSON.stringify(payload))
    setCompared(false)
    setMessage('')
    setMessageOk(false)
    lock.current = true
    inFlight.add(key)
    setBusy(true)
    const { kind, ...body } = operation
    let confirmed = false
    try {
      await postChatOperation(kind, body)
      confirmed = true
      if (alive.current) {
        setMessageOk(true)
        setMessage('Запрос завершён. Сверьте каталог перед следующим изменением.')
      }
    } catch {
      if (alive.current) setMessage('Результат не подтверждён. Не повторяйте запрос до сверки каталога.')
    } finally {
      inFlight.delete(key)
      lock.current = false
      announcePersisted(key)
      if (alive.current) setBusy(false)
    }
    // The server confirmed the change: read the catalog right away (a read, never a repeat of the write).
    if (confirmed && alive.current) void load(true)
  }
  const finish = () => {
    if (!pending || !compared || busy || inFlight.has(key)) return
    removePersisted(key)
    setCompared(false)
    setName('')
    setPlatform('')
    setMessage('')
    setMessageOk(false)
    onUpdated()
  }
  const disabled = busy || !!raw || !directory || !date
  return (
    <section className="chat-manage">
      <div className="eyebrow">Передачи</div>
      <h3 id="trading-chat-manage-title">Управление чатами</h3>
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
      {message &&
        (messageOk ? (
          <p role="status" className="chat-manage-ok">
            {message}
          </p>
        ) : (
          <p role="alert">{message}</p>
        ))}
      {raw ? (
        <button
          type="button"
          disabled={busy || inFlight.has(key)}
          onClick={() => {
            void load()
          }}
        >
          Сверить каталог чатов
        </button>
      ) : (
        <IconButton
          icon="refresh"
          label="Обновить каталог чатов"
          disabled={busy || inFlight.has(key)}
          onClick={() => {
            void load()
          }}
        />
      )}
      {raw && pending && compared && (
        <IconButton
          icon="check"
          label="Сверил каталог и продолжить"
          disabled={busy || inFlight.has(key)}
          onClick={finish}
        />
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
        <IconButton
          icon="plus"
          label="Добавить чат"
          className="icon-add"
          disabled={disabled || !name.trim() || !platform}
          onClick={() => {
            if (platform) void write({ kind: 'create', name: name.trim(), platform })
          }}
        />
      </div>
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
    </section>
  )
}
