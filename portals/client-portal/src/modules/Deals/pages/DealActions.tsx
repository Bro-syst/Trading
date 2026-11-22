import { useCallback, useRef, useState } from 'react'
import { useAuth } from '@/core/auth/useAuth'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ConfirmDialog } from '@/shared/ConfirmDialog'
import { projectApiError } from '@/core/api/errors'
import {
  editDeal,
  fetchDeal,
  fetchDealChats,
  transitionDeal,
  uploadDealDocuments,
  downloadDealDocument,
  type DealDetail,
} from '../api/dealsApi'
import { statusLabels } from './format'

type Props = { detail: DealDetail }
const nullable = (value: FormDataEntryValue | null) => (typeof value === 'string' && value.trim() ? value : null)
const flowSteps = ['created', 'under_review', 'in_progress', 'paid', 'completed']
const forwardCommands = ['review', 'execute', 'mark_paid', 'complete']
const commandLabels: Record<string, string> = {
  review: 'На рассмотрение',
  execute: 'На исполнение',
  mark_paid: 'Отметить оплату',
  complete: 'Завершить',
  cancel: 'Отменить',
  restore_cancelled: 'Вернуть ошибочно отменённую',
  correct_completed: 'Исправить завершение',
  correct_paid: 'Исправить отметку оплаты',
  archive: 'В архив',
  unarchive: 'Восстановить из архива',
}
export function DealActions({ detail }: Props) {
  const { user } = useAuth()
  return <DealActionsForUser key={`${user?.clientAccountId}:${user?.userId}:${detail.item.id}`} detail={detail} />
}
function DealActionsForUser({ detail }: Props) {
  const deal = detail.item
  const { user } = useAuth()
  const owner = user ? `${encodeURIComponent(user.clientAccountId)}:${encodeURIComponent(user.userId)}` : ''
  const marker = `deals-write-pending-v1:${owner}:${deal.id}`
  const client = useQueryClient()
  const chats = useQuery({ queryKey: ['deal-chats'], queryFn: ({ signal }) => fetchDealChats(signal) })
  const [pending, setPending] = useState(false)
  const lock = useRef(false)
  const [reviewed, setReviewed] = useState(false)
  const [notice, setNotice] = useState('')
  const [expectedVersion, setExpectedVersion] = useState(deal.version)
  const [draftStarted, setDraftStarted] = useState(false)
  const editable = !deal.archived
  const closed = ['completed', 'cancelled'].includes(deal.status)
  const [latest, setLatest] = useState<DealDetail | null>(null)
  const [staleReview, setStaleReview] = useState(false)
  const [staleLoadFailed, setStaleLoadFailed] = useState(false)
  const loadLatest = async () => {
    setStaleLoadFailed(false)
    try {
      setLatest(await fetchDeal(deal.id, new AbortController().signal))
    } catch {
      setStaleLoadFailed(true)
      setNotice('Не удалось загрузить актуальные данные для сравнения. Черновик сохранён.')
    }
  }
  const [command, setCommand] = useState('')
  const [commandVersion, setCommandVersion] = useState(deal.version)
  const [reason, setReason] = useState('')
  const reasonRef = useRef<HTMLTextAreaElement>(null)
  const [pendingEdit, setPendingEdit] = useState<unknown | null>(null)
  const cancelCommand = useCallback(() => setCommand(''), [])
  const cancelEdit = useCallback(() => setPendingEdit(null), [])
  const [unknown, setUnknown] = useState(() => {
    try {
      return !!sessionStorage.getItem(marker)
    } catch {
      return true
    }
  })
  const [unavailable, setUnavailable] = useState<number[]>([])
  const refresh = async () => {
    await client.invalidateQueries({ queryKey: ['deal', deal.id], refetchType: 'none' })
    await client.fetchQuery({
      queryKey: ['deal', deal.id],
      queryFn: ({ signal }) => fetchDeal(deal.id, signal),
      retry: false,
    })
    await client.invalidateQueries({ queryKey: ['deals'] })
  }
  const run = async (operation: () => Promise<unknown>, updateDraftVersion = false) => {
    if (lock.current || unknown) return
    lock.current = true
    try {
      sessionStorage.setItem(marker, 'pending')
    } catch {
      setNotice('Хранилище недоступно: запись не отправлена.')
      lock.current = false
      return
    }
    setPending(true)
    setNotice('')
    try {
      const result = await operation()
      if (
        updateDraftVersion &&
        result &&
        typeof result === 'object' &&
        'version' in result &&
        typeof result.version === 'string'
      )
        setExpectedVersion(result.version)
      await refresh()
      sessionStorage.removeItem(marker)
      setCommand('')
    } catch (error) {
      const safe = projectApiError(error)
      if (
        safe.code === 'api_response_contract_invalid' ||
        !safe.status ||
        safe.status < 400 ||
        safe.status >= 500 ||
        safe.status === 401
      ) {
        setUnknown(true)
        setCommand('')
        setNotice('Результат записи неизвестен. Обновите карточку и сверьте историю перед следующим действием.')
      } else {
        sessionStorage.removeItem(marker)
        setNotice(
          safe.status === 413
            ? 'Превышен размер загрузки: не более 10 МиБ на файл и 20 МиБ вместе.'
            : safe.code === 'deal_stale'
              ? 'Сделка изменилась. Черновик сохранён; обновите данные и сравните перед сохранением.'
              : 'Запрос отклонён. Проверьте данные и состояние сделки.',
        )
        if (safe.code === 'deal_executor_hidden') void chats.refetch()
        if (safe.code === 'deal_stale') {
          setStaleReview(true)
          setLatest(null)
          await loadLatest()
        }
      }
    } finally {
      lock.current = false
      setPending(false)
    }
  }
  const commands = deal.archived
    ? ['unarchive']
    : [
        ...{
          created: ['review', 'cancel'],
          under_review: ['execute', 'cancel'],
          in_progress: ['mark_paid', 'cancel'],
          paid: ['complete', 'correct_paid'],
          completed: ['correct_completed'],
          cancelled: ['restore_cancelled'],
        }[deal.status],
        'archive',
      ]
  const reasonRequired = ['restore_cancelled', 'correct_paid', 'correct_completed'].includes(command)
  const prior =
    command === 'restore_cancelled'
      ? [...detail.history].reverse().find((event) => event.kind === 'cancelled')?.before?.next_action
      : command === 'correct_completed'
        ? [...detail.history]
            .reverse()
            .find((event) => event.after.status === 'completed' && event.before?.status === 'paid')?.before?.next_action
        : null
  return (
    <>
      {notice && <p role="alert">{notice}</p>}
      {staleLoadFailed && (
        <button type="button" onClick={() => void loadLatest()}>
          Повторить загрузку актуальной сделки
        </button>
      )}
      {latest && (
        <section>
          <h2>Актуальная сделка для сравнения</h2>
          <p>
            Статус: {statusLabels[latest.item.status]} · {latest.item.archived ? 'В архиве' : 'Не в архиве'}
          </p>
          <p>
            Исполнитель: {latest.item.executor.name} · Плательщик: {latest.item.payer ?? 'Не указано'} · Сумма:{' '}
            {latest.item.amount ?? 'Не указано'} {latest.item.currency ?? ''}
          </p>
          <p>
            Проценты: {latest.item.source_percent ?? 'Не указано'} / {latest.item.sale_percent ?? 'Не указано'} ·
            Комментарий: {latest.item.comment ?? 'Не указано'}
          </p>
          <p>
            Действие: {latest.item.next_action.text ?? 'Не указано'} ·{' '}
            {latest.item.next_action.due_date ?? 'Дата не указана'} ·{' '}
            {latest.item.next_action.party ?? 'Сторона не указана'}
          </p>
          <button
            onClick={() => {
              setExpectedVersion(latest.item.version)
              setLatest(null)
              setStaleReview(false)
              setNotice('Сверьте черновик с актуальной сделкой перед сохранением.')
            }}
          >
            Использовать актуальную версию
          </button>
        </section>
      )}
      {unknown && (
        <div>
          <button
            onClick={() => {
              void refresh()
                .then(() => {
                  setReviewed(true)
                  setNotice('Сверьте обновлённую карточку и историю.')
                })
                .catch(() => setNotice('Не удалось обновить карточку. Повторите чтение перед сверкой.'))
            }}
          >
            Обновить для ручной сверки
          </button>
          {reviewed && (
            <button
              onClick={() => {
                try {
                  sessionStorage.removeItem(marker)
                  setUnknown(false)
                  setReviewed(false)
                  setNotice('Предыдущая запись сверена вручную.')
                } catch {
                  setNotice('Хранилище недоступно.')
                }
              }}
            >
              Я сверил результат записи
            </button>
          )}
        </div>
      )}
      <div className="deal-flow">
        <div className="deal-label">Статус сделки</div>
        <ol className="deal-steps" aria-label="Этапы сделки">
          {deal.status === 'cancelled' ? (
            <li className="deal-step deal-step-current deal-step-cancelled" aria-current="step">
              {statusLabels.cancelled}
            </li>
          ) : (
            flowSteps.map((step, index) => {
              const at = flowSteps.indexOf(deal.status)
              const state = index < at ? 'done' : index === at ? 'current' : 'next'
              return (
                <li
                  key={step}
                  className={`deal-step deal-step-${state}`}
                  aria-current={state === 'current' ? 'step' : undefined}
                >
                  {statusLabels[step]}
                </li>
              )
            })
          )}
        </ol>
        <div className="deal-commands">
          {commands.map((value) => (
            <button
              key={value}
              type="button"
              className={forwardCommands.includes(value) ? 'primary' : undefined}
              disabled={pending || unknown}
              onClick={() => {
                setCommandVersion(deal.version)
                setCommand(value)
                setReason('')
              }}
            >
              {commandLabels[value]}
            </button>
          ))}
        </div>
      </div>
      <details
        className="deal-edit"
        hidden={!editable}
        onToggle={(event) => {
          if (event.currentTarget.open && !draftStarted) {
            setDraftStarted(true)
            setExpectedVersion(deal.version)
          }
        }}
      >
        <summary>Редактировать</summary>
        {draftStarted && (
          <form
            onSubmit={(event) => {
              event.preventDefault()
              const data = new FormData(event.currentTarget)
              const executor = Number(data.get('executor'))
              const body = {
                version: expectedVersion,
                fields: {
                  ...(!closed && { executor_chat_id: executor }),
                  payer: nullable(data.get('payer')),
                  amount: nullable(data.get('amount')),
                  currency: nullable(data.get('currency')),
                  source_percent: nullable(data.get('source_percent')),
                  sale_percent: nullable(data.get('sale_percent')),
                  comment: nullable(data.get('comment')),
                  ...(!closed && {
                    next_action: {
                      text: nullable(data.get('action')),
                      due_date: nullable(data.get('due_date')),
                      party: nullable(data.get('party')),
                    },
                  }),
                },
              }
              if (!closed && executor !== deal.executor.id && deal.next_action.party === 'executor')
                setPendingEdit(body)
              else void run(() => editDeal(deal.id, body), true)
            }}
          >
            {!closed && (
              <label>
                Исполнитель{' '}
                <select name="executor" defaultValue={deal.executor.id}>
                  {chats.data
                    ?.filter((chat) => !chat.hidden || chat.id === deal.executor.id)
                    .map((chat) => (
                      <option key={chat.id} value={chat.id}>
                        {chat.name}
                        {chat.hidden && ' (скрыт)'}
                      </option>
                    ))}
                  {!chats.data?.some((chat) => chat.id === deal.executor.id) && (
                    <option value={deal.executor.id}>{deal.executor.name}</option>
                  )}
                </select>
              </label>
            )}
            <label>
              Плательщик <input name="payer" defaultValue={deal.payer ?? ''} maxLength={500} />
            </label>
            <label>
              Сумма <input name="amount" defaultValue={deal.amount ?? ''} pattern="\d{1,12}(\.\d{1,6})?" />
            </label>
            <label>
              Валюта <input name="currency" defaultValue={deal.currency ?? ''} maxLength={32} />
            </label>
            <label>
              Процент источника{' '}
              <input name="source_percent" defaultValue={deal.source_percent ?? ''} pattern="-?\d{1,12}(\.\d{1,6})?" />
            </label>
            <label>
              Процент продажи{' '}
              <input name="sale_percent" defaultValue={deal.sale_percent ?? ''} pattern="-?\d{1,12}(\.\d{1,6})?" />
            </label>
            <label>
              Комментарий <textarea name="comment" defaultValue={deal.comment ?? ''} maxLength={5000} />
            </label>
            {!closed && (
              <>
                <label>
                  Действие <input name="action" defaultValue={deal.next_action.text ?? ''} maxLength={1000} />
                </label>
                <label>
                  Дата <input type="date" name="due_date" defaultValue={deal.next_action.due_date ?? ''} />
                </label>
                <label>
                  Сторона{' '}
                  <select name="party" defaultValue={deal.next_action.party ?? ''}>
                    <option value="">Не указано</option>
                    <option value="source">Источник</option>
                    <option value="executor">Исполнитель</option>
                  </select>
                </label>
              </>
            )}
            <button disabled={pending || unknown || staleReview}>Сохранить</button>
          </form>
        )}
      </details>
      <ConfirmDialog
        isOpen={pendingEdit !== null}
        title="Изменить исполнителя"
        description="Действие для исполнителя будет относиться к новому чату."
        confirmLabel="Сохранить"
        isSubmitting={pending}
        onCancel={cancelEdit}
        onConfirm={() => {
          const body = pendingEdit
          void run(() => editDeal(deal.id, body), true).then(() => setPendingEdit(null))
        }}
      />
      <ConfirmDialog
        isOpen={!!command}
        title={commandLabels[command] ?? ''}
        initialFocusRef={reasonRequired || command === 'cancel' ? reasonRef : undefined}
        description={
          command === 'complete'
            ? 'Текущее действие будет очищено.'
            : command === 'archive' && !closed
              ? 'Незавершённая сделка будет перемещена в архив и исчезнет из работы и напоминаний. Её статус не изменится.'
              : command === 'correct_paid'
                ? 'Это исправление ошибочной отметки, а не возврат денег.'
                : 'Подтвердите действие.'
        }
        confirmLabel="Подтвердить"
        isSubmitting={pending}
        onCancel={cancelCommand}
        onConfirm={() => {
          if (reasonRequired && !reason.trim()) {
            setNotice('Укажите причину.')
            return
          }
          void run(() =>
            transitionDeal(deal.id, {
              version: commandVersion,
              command,
              reason: reason.trim() || null,
              confirmed: true,
            }),
          )
        }}
      >
        {notice && <p role="alert">{notice}</p>}
        {(reasonRequired || command === 'cancel') && (
          <label>
            Причина{' '}
            <textarea
              ref={reasonRef}
              value={reason}
              maxLength={2000}
              onChange={(event) => setReason(event.target.value)}
            />
          </label>
        )}
        {prior && (
          <p>
            Прежнее действие: {prior.text ?? 'Не указано'} · {prior.due_date ?? 'Дата не указана'} ·{' '}
            {prior.party ?? 'Сторона не указана'}. При необходимости назначьте его вручную после восстановления.
          </p>
        )}
      </ConfirmDialog>
      {(!deal.archived || detail.documents.length > 0) && <h2 className="deal-files-title">Файлы</h2>}
      {!deal.archived && (
        <form
          className="deal-upload"
          onSubmit={(event) => {
            event.preventDefault()
            const form = event.currentTarget
            const files = Array.from((form.elements.namedItem('files') as HTMLInputElement).files ?? [])
            if (
              !files.length ||
              files.length > 10 ||
              files.some((file) => file.size < 1 || file.size > 10 * 1024 * 1024) ||
              files.reduce((sum, file) => sum + file.size, 0) > 20 * 1024 * 1024
            ) {
              setNotice('Выберите 1–10 файлов до 10 МиБ каждый и 20 МиБ вместе.')
              return
            }
            void run(async () => {
              const encoded = await Promise.all(
                files.map(async (file) => {
                  const bytes = new Uint8Array(await file.arrayBuffer())
                  let binary = ''
                  for (const byte of bytes) binary += String.fromCharCode(byte)
                  return { name: file.name, data: btoa(binary), kind: nullable(new FormData(form).get('kind')) }
                }),
              )
              await uploadDealDocuments(deal.id, {
                operation_id: crypto.randomUUID(),
                version: deal.version,
                files: encoded,
              })
              form.reset()
            })
          }}
        >
          <label>
            Новые файлы <input name="files" type="file" multiple required />
          </label>
          <label>
            Тип{' '}
            <select name="kind">
              <option value="">Не указан</option>
              <option value="invoice">Счёт</option>
              <option value="contract">Договор</option>
              <option value="payment_confirmation">Платёжка</option>
              <option value="other">Другой</option>
            </select>
          </label>
          <button disabled={pending || unknown}>Загрузить</button>
        </form>
      )}
      <ul className="deal-files">
        {detail.documents.map((file) => (
          <li key={file.id}>
            <span className="deal-file-name">{file.name}</span>
            <span className="deal-file-state">
              {unavailable.includes(file.id) || ['missing', 'corrupt'].includes(file.availability)
                ? 'Недоступен'
                : file.availability === 'unchecked'
                  ? 'Доступность не проверена'
                  : 'Доступен'}
            </span>
            <button
              onClick={() => {
                void downloadDealDocument(deal.id, file.id)
                  .then((blob) => {
                    const url = URL.createObjectURL(blob)
                    const link = document.createElement('a')
                    link.href = url
                    link.download = file.name
                    link.click()
                    URL.revokeObjectURL(url)
                  })
                  .catch((error: unknown) => {
                    if (projectApiError(error).status === 410) setUnavailable((ids) => [...ids, file.id])
                    setNotice('Файл недоступен или скачивание не удалось.')
                  })
              }}
            >
              Скачать
            </button>
          </li>
        ))}
      </ul>
    </>
  )
}
