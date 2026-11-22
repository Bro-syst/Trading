import { memo, useEffect, useRef, useState, type MouseEvent } from 'react'
import { Link, useInRouterContext } from 'react-router-dom'
import { z } from 'zod'
import { useAuth } from '@/core/auth/useAuth'
import { usePersistedValue } from '../model/persistedState'
import { cardDraftKey, storageOwner } from '../model/storageKeys'
import { bankKeyLabels, bankKeyStatus } from '../model/bankKey'
import { cardSchema } from '../model/tradingSchema'
import { CardDetails } from './CardDetails'
import { CardEditor } from './CardEditor'
import { PublicTextEditor } from './PublicTextEditor'
import { DocumentUpload, hasAnyDocumentWork } from './DocumentUpload'
import { Documents } from './Documents'
import { SourceMessage } from './SourceMessage'
import { unknownLabels } from '../model/unknownLabels'

type Card = z.infer<typeof cardSchema>
function text(value: unknown, fallback = 'не указано') {
  return (typeof value === 'string' && value.trim()) || (typeof value === 'number' && Number.isFinite(value))
    ? String(value)
    : fallback
}
const formatDay = (iso: string) => (/^\d{4}-\d{2}-\d{2}$/.test(iso) ? iso.split('-').reverse().join('.') : iso)
function object(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value) ? (value as Record<string, unknown>) : {}
}
function summaryText(
  value: string,
  company: string,
  inn: string | null,
  signal: string,
  rate: unknown,
  unit: string,
  delivery: unknown,
  companyVat: string,
  vat: Record<string, unknown>,
  comment: unknown,
) {
  let lines = value.split('\n')
  const header = `${company} — ИНН ${inn || 'не указан'}`
  if (lines[0].replace(/\r$/, '') === header) lines = lines.slice(1)
  const commentStart = lines.findIndex((line) => /^\s*Комментарий:/.test(line))
  const signalLines = lines.filter(
    (line, index) => (commentStart < 0 || index < commentStart) && line.replace(/\r$/, '').startsWith('Светофор:'),
  )
  const expected = (
    { зелёный: '🟢 зелёный', жёлтый: '🟡 жёлтый', красный: '🔴 красный', 'не указан': 'не указан' } as Record<
      string,
      string
    >
  )[signal]
  const exactSignal =
    !!expected && signalLines.length === 1 && signalLines[0].replace(/\r$/, '') === `Светофор: ${expected}`
  const signalMismatch = signalLines.length > 0 && !exactSignal
  const normalize = (v: unknown) =>
    String(v ?? '')
      .trim()
      .toLowerCase()
      .replace(/ё/g, 'е')
      .replace(/\s+/g, ' ')
      .replace(/[–—]/g, '-')
      .replace(/\s*-\s*/g, '-')
  const normVat = (v: unknown) => normalize(v).replace(/^ндс\s*/, '')
  const knownVat = (v: unknown) => v && !['не указан', 'не установлено', 'есть расхождение'].includes(normalize(v))
  const values = [vat.value, companyVat].filter(knownVat).map(normVat)
  const compatibleVat =
    vat.status !== 'conflict' &&
    normalize(companyVat) !== 'есть расхождение' &&
    values.length &&
    new Set(values).size === 1
      ? values[0]
      : null
  const normRate = (v: unknown) => normalize(v).replace(/,/g, '.').replace(/\s/g, '')
  const targetRate = rate == null || rate === '' ? null : normRate(`${rate}${unit}`)
  const count = (prefix: string) => lines.filter((line) => line.startsWith(prefix)).length
  let inComment = false
  const preview = lines
    .filter((line) => {
      if (/^\s*Комментарий:/.test(line)) inComment = true
      if (inComment) return true
      if (exactSignal && line === signalLines[0]) return false
      if (line.startsWith('НДС: ') && count('НДС: ') === 1 && compatibleVat && normVat(line.slice(5)) === compatibleVat)
        return false
      if (line.startsWith('Цена: ') && count('Цена: ') === 1 && targetRate && normRate(line.slice(6)) === targetRate)
        return false
      if (
        line.startsWith('Выдача: ') &&
        count('Выдача: ') === 1 &&
        delivery != null &&
        normalize(line.slice(8)) === normalize(delivery)
      )
        return false
      return true
    })
    .join('\n')
  const splitLines = (v: string) => {
    const normalized = [28, 29, 30].reduce((text, code) => text.split(String.fromCharCode(code)).join('\n'), v)
    const parts = normalized.split(/\r\n|[\n\r\v\f\x85\u2028\u2029]/)
    if (parts.at(-1) === '') parts.pop()
    return parts
  }
  const actual = splitLines(value)
  const expectedComment = splitLines(`Комментарий: ${String(comment ?? '')}`)
  const start = actual.findIndex((line) => line.trim().startsWith('Комментарий:'))
  const duplicate =
    !!comment &&
    start >= 0 &&
    actual.slice(start).length === expectedComment.length &&
    actual.slice(start).every((line, index) => line === expectedComment[index])
  return {
    preview,
    signalMismatch,
    commentDuplicate: duplicate,
    commentMismatch: !!comment && start >= 0 && !duplicate,
  }
}
// Memoized: the page re-renders on every keystroke of the filters, and the props below are kept stable by the callers.
export const OfferCard = memo(function OfferCard({
  card,
  onUpdated,
  onSaved,
  onWithdraw,
  lifecyclePending,
  cardStale,
  selected,
  selectionDisabled,
  onSelect,
  highlight,
}: {
  card: Card
  onUpdated: () => void
  onSaved: (item: Card) => void
  onWithdraw?: (item: Card) => void
  lifecyclePending?: boolean
  cardStale?: boolean
  // The checkbox of the common-text selection is shown only when onSelect is given.
  selected?: boolean
  selectionDisabled?: boolean
  onSelect?: (termId: number, checked: boolean) => void
  // The card of the offer that has just been created: marked and brought into view once.
  highlight?: boolean
}) {
  const { user } = useAuth()
  const inRouter = useInRouterContext()
  const [navigationBlocked, setNavigationBlocked] = useState(false)
  const item = useRef<HTMLLIElement>(null)
  useEffect(() => {
    if (highlight) item.current?.scrollIntoView?.({ block: 'center', behavior: 'smooth' })
  }, [highlight])
  const guardNavigation = (event: MouseEvent<HTMLAnchorElement>) => {
    if (user && hasAnyDocumentWork(storageOwner(user.clientAccountId, user.userId))) {
      event.preventDefault()
      setNavigationBlocked(true)
    }
  }
  const key = user ? cardDraftKey(storageOwner(user.clientAccountId, user.userId), card.date, card.term_id) : ''
  const raw = usePersistedValue(key || null)
  let bankDraft: Record<string, unknown> = {}
  try {
    const value = raw ? JSON.parse(raw)?.fields : null
    if (value && typeof value === 'object') bankDraft = value
  } catch {
    /* ignore damaged draft */
  }
  const bankValue = (name: 'bik' | 'account') =>
    Object.prototype.hasOwnProperty.call(bankDraft, name) ? bankDraft[name] : card.client_fields[name]
  const field = (name: string, fallback: unknown) =>
    Object.prototype.hasOwnProperty.call(card.client_fields, name) ? card.client_fields[name] : fallback
  const terms = card.terms
  const invoice = object(card.invoice)
  const vat = object(card.vat_condition)
  const companyVat = object(card.company_vat)
  const publicText = object(card.public_text)
  const comment = object(card.client_comment)
  // The number itself says that the INN is given; only a confirmed or conflicting state adds information.
  // «Указан, но не проверен» is the usual case and is covered by the list of questions below and by the card details.
  const identityNote = card.inn
    ? ({ verified: 'подтверждено', conflict: 'есть расхождение' } as Record<string, string>)[String(card.inn_status)]
    : undefined
  const platform =
    card.source_platform === 'telegram'
      ? 'Telegram'
      : card.source_platform === 'whatsapp'
        ? 'WhatsApp'
        : 'мессенджер не указан'
  const subject = field(
    'subject',
    terms.purpose ?? terms.purposes ?? terms.assignment ?? terms.category ?? invoice.subject,
  )
  const price = field('final_rate', card.final_rate)
  const unit = Object.prototype.hasOwnProperty.call(card.client_fields, 'final_rate')
    ? '%'
    : terms.rate_unit === 'percent'
      ? '%'
      : text(terms.rate_unit, '')
  const delivery = field(
    'delivery',
    terms.delivery ?? terms.delivery_time ?? terms.duration_text ?? terms.duration ?? terms.term,
  )
  const color = terms.traffic_light ?? terms.signal ?? terms.color
  const colorName =
    typeof color === 'string'
      ? ((
          {
            green: 'зелёный',
            yellow: 'жёлтый',
            red: 'красный',
            зеленый: 'зелёный',
            зелёная: 'зелёный',
            зеленая: 'зелёный',
            желтый: 'жёлтый',
            жёлтая: 'жёлтый',
            желтая: 'жёлтый',
            красная: 'красный',
          } as Record<string, string>
        )[color] ?? color)
      : 'не указан'
  const vatName = vat.status === 'conflict' ? 'есть расхождение' : text(vat.value)
  const preview =
    typeof publicText.preview === 'string'
      ? publicText.preview
      : typeof publicText.text === 'string'
        ? publicText.text
        : ''
  const companyVatName = companyVat.conflict === true ? 'есть расхождение' : text(companyVat.value, 'не указан')
  const summary = summaryText(
    preview,
    card.company,
    card.inn,
    colorName,
    price,
    unit,
    delivery,
    companyVatName,
    vat,
    comment.text,
  )
  const bankKey = bankKeyStatus(bankValue('bik'), bankValue('account'))
  const brief = (
    <>
      <span className="offer-title">
        <strong>{card.company}</strong>
        <span>
          {card.inn ? `ИНН ${card.inn}` : 'ИНН не указан'}
          {identityNote ? ` · ${identityNote}` : ''}
        </span>
      </span>
      <span className="offer-source">
        {formatDay(card.date)} · {card.source_chat} · {platform} ·{' '}
        {card.offer_type === 'invoice' ? 'Оплата счёта' : 'Компания'} · Светофор:{' '}
        <span
          className={`tl tl-${({ зелёный: 'green', жёлтый: 'yellow', красный: 'red' } as Record<string, string>)[colorName] ?? 'none'}`}
          aria-hidden="true"
        />
        {colorName}
      </span>
      <span className="offer-facts">
        <span>
          Назначение: <b>{text(subject)}</b>
        </span>
        <span>
          Цена:{' '}
          <b>
            {text(price, 'не согласована')}
            {price !== null && price !== undefined && price !== '' && unit ? ` ${unit}` : ''}
          </b>
        </span>
        <span>
          {Object.prototype.hasOwnProperty.call(card.client_fields, 'final_rate') ? 'Прежняя наценка:' : 'Наценка:'}{' '}
          <b>{card.markup == null ? 'не согласована' : `${text(card.markup)} п.п.`}</b>
        </span>
        <span>
          НДС предложения: <b>{vatName}</b>
        </span>
        <span>
          НДС компании: <b>{companyVat.conflict === true ? 'есть расхождение' : text(companyVat.value, 'не указан')}</b>
        </span>
        <span>
          Выдача: <b>{text(delivery)}</b>
        </span>
        {bankKey !== 'unchecked' && (
          <span>
            Ключ счёта: <b>{bankKeyLabels[bankKey]}</b>
          </span>
        )}
      </span>
      {card.offer_type === 'invoice' && (
        <span className="offer-invoice">
          Счёт № {text(invoice.number)} · Предмет: {text(invoice.subject)} · Сумма: {text(invoice.amount)}{' '}
          {text(invoice.currency, '(валюта не указана)')}
        </span>
      )}
      {preview && (
        <span className="offer-client-text">
          {publicText.stale === true
            ? 'Текст устарел — проверьте: '
            : publicText.revision == null
              ? 'Заготовка — проверьте: '
              : 'Текст для клиента: '}
          {summary.preview}
          {summary.signalMismatch && <span> Светофор в тексте отличается от светофора карточки — проверьте.</span>}
        </span>
      )}
      {typeof comment.text === 'string' && comment.text && !summary.commentDuplicate && (
        <span className="offer-client-text">
          Комментарий: {comment.text}
          {summary.commentMismatch && (
            <span> Комментарий в тексте отличается от сохранённого комментария — проверьте.</span>
          )}
        </span>
      )}
      {card.unknown.length > 0 && (
        <span className="offer-unknown">
          Требует проверки:{' '}
          {card.unknown.map((x) => unknownLabels[x] ?? 'требуется дополнительная проверка').join(', ')}
        </span>
      )}
    </>
  )
  return (
    <li ref={item} id={`offer-${card.term_id}`} className={`card offer-card${highlight ? ' offer-card-new' : ''}`}>
      {onSelect && (
        <label className="offer-selection">
          <input
            type="checkbox"
            aria-label={`Выбрать предложение ${card.company}, вариант ${card.term_id}`}
            checked={!!selected}
            disabled={selectionDisabled}
            onChange={(event) => onSelect(card.term_id, event.target.checked)}
          />{' '}
          Выбрать
        </label>
      )}
      <details className="offer-disclosure">
        <summary
          className="offer-summary"
          onKeyDown={(event) => {
            if (event.key === 'Enter' || event.key === ' ') {
              event.preventDefault()
              const details = event.currentTarget.parentElement
              if (details instanceof HTMLDetailsElement) details.open = !details.open
            }
          }}
        >
          {brief}
          <span className="offer-toggle-hint">Редактирование и файлы</span>
        </summary>
        <div className="offer-body">
          <fieldset disabled={lifecyclePending}>
            <div className="offer-actions">
              {inRouter ? (
                <>
                  <Link to={`/deals/new?term_id=${card.term_id}`} onClick={guardNavigation}>
                    Создать сделку
                  </Link>
                  <Link to={`/deals?term_id=${card.term_id}`} onClick={guardNavigation}>
                    Сделки по предложению
                  </Link>
                </>
              ) : (
                <>
                  <a href={`/deals/new?term_id=${card.term_id}`} onClick={guardNavigation}>
                    Создать сделку
                  </a>
                  <a href={`/deals?term_id=${card.term_id}`} onClick={guardNavigation}>
                    Сделки по предложению
                  </a>
                </>
              )}
              {onWithdraw && (
                <button
                  type="button"
                  className="secondary withdraw"
                  disabled={cardStale}
                  onClick={() => onWithdraw(card)}
                >
                  Снять предложение
                </button>
              )}
            </div>
            {navigationBlocked && <p role="alert">Завершите работу с выбранными файлами перед переходом к сделкам.</p>}
            <fieldset disabled={cardStale}>
              <CardEditor card={card} onSaved={onSaved} />
            </fieldset>
            <Documents documents={card.documents} companyDocuments={card.company_documents} />
            <DocumentUpload card={card} onUpdated={onUpdated} paused={cardStale} />
            <fieldset disabled={cardStale}>
              <PublicTextEditor card={card} onSaved={onSaved} />
            </fieldset>
            <SourceMessage id={card.message_id} />
            <CardDetails card={card} />
          </fieldset>
        </div>
      </details>
    </li>
  )
})
