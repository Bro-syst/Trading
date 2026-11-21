import { useEffect, useRef, useState } from 'react'
import { apiClient } from '@/core/api/apiClient'

type Document = {
  id: number
  name: string
  intact: boolean
  classification: string
  status: string
  confirmation: Record<string, unknown>
  uploadedAt: string
  uploadedByUser: boolean
  invoiceId: number | null
}
const statusLabels: Record<string, string> = {
  verified: 'подтверждён',
  unverified: 'не подтверждён',
  pending: 'не подтверждён',
  conflict: 'есть расхождение',
  rejected: 'есть расхождение',
}
const classLabels: Record<string, string> = {
  invoice: 'Файл счёта',
  company: 'Документ компании',
  legacy: 'Документ компании',
}
function parseDocument(value: unknown): Document | null {
  if (!value || typeof value !== 'object') return null
  const item = value as Record<string, unknown>
  if (
    typeof item.id !== 'number' ||
    !Number.isSafeInteger(item.id) ||
    item.id <= 0 ||
    typeof item.name !== 'string' ||
    typeof item.intact !== 'boolean'
  )
    return null
  return {
    id: item.id,
    name: item.name,
    intact: item.intact,
    classification: typeof item.classification === 'string' ? item.classification : '',
    status: typeof item.status === 'string' ? item.status : '',
    confirmation:
      item.confirmation && typeof item.confirmation === 'object' && !Array.isArray(item.confirmation)
        ? (item.confirmation as Record<string, unknown>)
        : {},
    uploadedAt: typeof item.uploaded_at === 'string' ? item.uploaded_at : '',
    uploadedByUser: item.uploaded_by_user === true,
    invoiceId: typeof item.invoice_id === 'number' ? item.invoice_id : null,
  }
}
function FileRow({ file }: { file: Document }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(false)
  const controller = useRef<AbortController | null>(null)
  const details = useRef<HTMLDetailsElement | null>(null)
  useEffect(() => {
    const closeOutside = (event: MouseEvent) => {
      const node = details.current
      if (node?.open && event.target instanceof Node && !node.contains(event.target)) node.open = false
    }
    const closeEscape = (event: KeyboardEvent) => {
      const node = details.current
      if (event.key === 'Escape' && node?.open) node.open = false
    }
    document.addEventListener('click', closeOutside)
    document.addEventListener('keydown', closeEscape)
    return () => {
      controller.current?.abort()
      document.removeEventListener('click', closeOutside)
      document.removeEventListener('keydown', closeEscape)
    }
  }, [])
  const download = async () => {
    if (controller.current) return
    const request = new AbortController()
    controller.current = request
    setBusy(true)
    setError(false)
    try {
      const response = await apiClient.get(`/api/client/v1/trading/documents/${file.id}`, {
        responseType: 'blob',
        signal: request.signal,
      })
      if (request.signal.aborted) return
      if (!(response.data instanceof Blob)) throw new Error('Неверный ответ')
      const url = URL.createObjectURL(response.data)
      try {
        const link = document.createElement('a')
        link.href = url
        link.download =
          Array.from(file.name, (ch) =>
            ch === '/' || ch === '\\' || ch.charCodeAt(0) < 32 || ch.charCodeAt(0) === 127 ? '_' : ch,
          ).join('') || 'Документ'
        document.body.appendChild(link)
        link.click()
        link.remove()
      } finally {
        URL.revokeObjectURL(url)
      }
    } catch {
      if (!request.signal.aborted) setError(true)
    } finally {
      controller.current = null
      if (!request.signal.aborted) setBusy(false)
    }
  }
  return (
    <li>
      <span>{file.name || 'Документ'}</span> · {classLabels[file.classification] ?? 'Тип не указан'} ·{' '}
      {statusLabels[file.status] ?? 'статус не указан'}{' '}
      {file.intact ? (
        <button
          type="button"
          className="secondary"
          disabled={busy}
          onClick={() => {
            void download()
          }}
        >
          {busy ? 'Скачиваем…' : `Скачать ${file.name || 'документ'}`}
        </button>
      ) : (
        <span>Файл недоступен или изменён</span>
      )}
      <details ref={details}>
        <summary>Информация о файле {file.name || 'Документ'}</summary>
        <p>
          Основание проверки:{' '}
          {(
            {
              user: 'пользователь',
              document_or_external: 'документ или внешний источник',
              unspecified: 'не указано',
            } as Record<string, string>
          )[String(file.confirmation.kind)] ?? 'не указано'}{' '}
          · источник: {typeof file.confirmation.source === 'string' ? file.confirmation.source : 'не указан'} · дата:{' '}
          {typeof file.confirmation.at === 'string' ? file.confirmation.at : 'не указана'} · причина:{' '}
          {typeof file.confirmation.reason === 'string' ? file.confirmation.reason : 'не указана'}
        </p>
        {file.uploadedByUser && <p>Добавлен пользователем · дата: {file.uploadedAt || 'не указана'}</p>}
        {file.classification === 'invoice' && <p>Счёт: {file.invoiceId ?? 'не указан'}</p>}
      </details>
      {error && <p role="alert">Не удалось скачать файл. Проверьте доступ и целостность, затем повторите.</p>}
    </li>
  )
}
export function Documents({ documents, companyDocuments }: { documents: unknown; companyDocuments: unknown }) {
  const primary = Array.isArray(documents) ? documents : []
  const other = Array.isArray(companyDocuments) ? companyDocuments : []
  const ids = new Set(
    primary
      .map(parseDocument)
      .filter((file): file is Document => !!file)
      .map((file) => file.id),
  )
  const additional = other.filter((value) => {
    const file = parseDocument(value)
    if (!file) return true
    if (ids.has(file.id)) return false
    ids.add(file.id)
    return true
  })
  if (!primary.length && !additional.length) return <p>Документы не указаны.</p>
  const list = (items: unknown[]) => (
    <ul>
      {items.map((value, index) => {
        const file = parseDocument(value)
        return file ? (
          <FileRow key={file.id} file={file} />
        ) : (
          <li key={`invalid-${index}`}>Сведения о документе неполны; обновите карточку.</li>
        )
      })}
    </ul>
  )
  return (
    <section aria-label="Документы">
      <h4>Документы предложения</h4>
      {primary.length ? list(primary) : <p>Не указаны.</p>}
      {additional.length > 0 && (
        <>
          <h4>Другие документы компании</h4>
          <p>Связь этих документов с данным предложением отдельно не подтверждена.</p>
          {list(additional)}
        </>
      )}
    </section>
  )
}
