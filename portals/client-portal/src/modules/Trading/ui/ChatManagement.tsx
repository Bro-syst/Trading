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
// Does the freshly read catalog already show what the stored intent asked for? null: nothing to compare.
function showsResult(op: Operation, chats: Chat[] | null): boolean | null {
  if (!chats) return null
  if (op.kind === 'create') return chats.some((chat) => chat.name === op.name && chat.platform === op.platform)
  const chat = chats.find((item) => item.id === op.chat_id)
  if (!chat) return false
  if (op.kind === 'recipient') return chat.recipient === op.enabled
  if (op.kind === 'platform') return chat.platform === op.platform
  return chat.hidden === op.hidden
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
  const load = async (afterWrite = false, confirmedOp?: Operation) => {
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
      const op = confirmedOp ?? pending?.operation
      if (op && showsResult(op, chats) === true) {
        // The fresh catalog already shows the result of the remembered change: that is the comparison the user
        // would make by hand, so the record is released without a click (a read only, never a repeated write).
        removePersisted(key)
        setCompared(false)
        setName('')
        setPlatform('')
        setMessageOk(true)
        setMessage(
          confirmedOp
            ? 'Готово: изменение выполнено и видно в списке чатов.'
            : 'Предыдущее изменение найдено в списке чатов: всё в порядке.',
        )
      } else {
        // After a confirmed write the intent record exists even though this render still holds the old value.
        setCompared(afterWrite || !!raw)
      }
      onUpdated()
    } catch {
      if (alive.current) {
        setCompared(false)
        setMessageOk(false)
        setMessage('Не удалось загрузить список чатов. Повторите чтение.')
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
    try {
      await postChatOperation(kind, body)
      if (alive.current) {
        setMessageOk(true)
        setMessage('Сервер подтвердил запрос. Проверяем список чатов…')
      }
    } catch {
      if (alive.current)
        setMessage(
          'Результат не подтверждён: ответ сервера не получен. Мы не повторяем запрос сами, чтобы не создать дубль.',
        )
    } finally {
      inFlight.delete(key)
      lock.current = false
      announcePersisted(key)
      if (alive.current) setBusy(false)
    }
    // Read the catalog right away, also after an unknown outcome (a read, never a repeat of the write).
    if (alive.current) void load(true, operation)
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
  const matched = pending && compared ? showsResult(pending.operation, directory) : null
  const idle = busy || inFlight.has(key)
  return (
    <section className="chat-manage">
      <header className="chat-manage-head">
        <div>
          <div className="eyebrow">Передачи</div>
          <h3 id="trading-chat-manage-title">Управление чатами</h3>
        </div>
        {!raw && (
          <IconButton icon="refresh" label="Обновить список чатов" disabled={idle} onClick={() => void load()} />
        )}
      </header>
      <p className="chat-manage-hint">
        Скрытие и снятие роли не удаляют историю. Создание чата не назначает получателя.
      </p>
      {raw && (
        <section role="status" className="chat-manage-pending">
          <p>
            {pending
              ? `Незавершённая операция: ${describe(pending.operation)}.`
              : 'Сведения о попытке повреждены: неизвестно, выполнялось ли последнее изменение. Проверьте список чатов.'}
          </p>
          <p>
            Неизвестно, выполнено ли это изменение: ответ сервера не получен. Чтобы не создать дубль, мы не отправляем
            запрос повторно, а новые изменения приостановлены.
          </p>
          {matched !== null && (
            <p className={matched ? 'pending-match' : 'pending-nomatch'}>
              {matched
                ? 'Изменение уже видно в списке чатов: можно продолжать.'
                : 'В списке чатов ниже этого изменения не видно. Если вы уверены, что оно не выполнено, нажмите «Продолжить» и повторите его.'}
            </p>
          )}
          <div className="pending-actions">
            <button type="button" disabled={idle} onClick={() => void load()}>
              Проверить ещё раз
            </button>
            {pending && compared && (
              <button type="button" className="primary" disabled={idle} onClick={finish}>
                Продолжить
              </button>
            )}
          </div>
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
      <div className="chat-create">
        <input
          aria-label="Название нового чата"
          placeholder="Название нового чата"
          value={name}
          disabled={disabled}
          onChange={(event) => setName(event.target.value)}
        />
        <select
          aria-label="Мессенджер нового чата"
          value={platform}
          disabled={disabled}
          onChange={(event) => {
            const value = event.target.value
            setPlatform(value === 'telegram' || value === 'whatsapp' ? value : '')
          }}
        >
          <option value="">Мессенджер</option>
          <option value="telegram">Telegram</option>
          <option value="whatsapp">WhatsApp</option>
        </select>
        <IconButton
          icon="plus"
          label="Добавить чат"
          className="icon-add icon-add-inline"
          disabled={disabled || !name.trim() || !platform}
          onClick={() => {
            if (platform) void write({ kind: 'create', name: name.trim(), platform })
          }}
        />
      </div>
      {directory && (
        <ul className="chat-manage-list">
          {directory.map((chat) => (
            <li key={chat.id} className="chat-manage-row">
              <span className="chat-row-info">
                <strong>{chat.name}</strong>
                <span>
                  {platformName(chat.platform)} · {chat.recipient ? 'получатель' : 'не получатель'} ·{' '}
                  {chat.hidden ? 'скрыт' : 'видим'}
                </span>
              </span>
              <select
                aria-label={`Мессенджер ${chat.name}`}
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
              <span className="chat-row-actions">
                <button
                  type="button"
                  disabled={disabled}
                  aria-label={chat.recipient ? `Снять получателя: ${chat.name}` : `Назначить получателя: ${chat.name}`}
                  onClick={() => {
                    void write({
                      kind: 'recipient',
                      chat_id: chat.id,
                      enabled: !chat.recipient,
                      reason: 'Решение пользователя в интерфейсе',
                    })
                  }}
                >
                  {chat.recipient ? 'Снять получателя' : 'Назначить получателем'}
                </button>
                <button
                  type="button"
                  disabled={disabled}
                  aria-label={chat.hidden ? `Показать чат: ${chat.name}` : `Скрыть чат: ${chat.name}`}
                  onClick={() => {
                    void write({
                      kind: 'visibility',
                      chat_id: chat.id,
                      hidden: !chat.hidden,
                      reason: 'Решение пользователя в интерфейсе',
                    })
                  }}
                >
                  {chat.hidden ? 'Показать' : 'Скрыть'}
                </button>
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
