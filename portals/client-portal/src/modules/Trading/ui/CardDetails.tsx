import { z } from 'zod'
import { cardSchema } from '../model/tradingSchema'
type Card = z.infer<typeof cardSchema>
function display(value: unknown): string {
  if (value === null || value === undefined || value === '') return 'Не указано'
  if (Array.isArray(value)) return value.map(display).join('; ') || 'Не указано'
  if (typeof value === 'object') return 'Сложное условие — требуется проверка исходника'
  return String(value)
}
function object(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value) ? (value as Record<string, unknown>) : {}
}
export function CardDetails({ card, open = false }: { card: Card; open?: boolean }) {
  const identity = object(card.identity_confirmation)
  const identityStatus = !card.inn
    ? 'ИНН не указан'
    : ((
        {
          verified: 'подтверждено',
          unverified: 'ИНН указан; внешняя проверка не зафиксирована',
          missing: 'ИНН не указан',
          conflict: 'есть расхождение',
        } as Record<string, string>
      )[String(card.inn_status)] ?? 'статус не указан')
  const identityKind =
    (
      {
        user: 'пользователь',
        document_or_external: 'документ или внешний источник',
        unspecified: 'не указано',
      } as Record<string, string>
    )[String(identity.kind)] ?? 'не указано'
  const invoice = object(card.invoice)
  const publicText = object(card.public_text)
  const comment = object(card.client_comment)
  const vat = object(card.vat_condition)
  const companyVat = object(card.company_vat)
  const field = (name: string, fallback: unknown) =>
    Object.prototype.hasOwnProperty.call(card.client_fields, name) ? card.client_fields[name] : fallback
  const finalRate = field('final_rate', card.final_rate)
  const val = (...keys: string[]) => {
    for (const key of keys) {
      const v = card.terms[key] ?? card[key]
      if (v !== null && v !== undefined && v !== '') return v
    }
    return null
  }
  const rateUnit = val('rate_unit') === 'percent' ? '%' : val('rate_unit')
  const sourceRate =
    val('rate_text') ??
    (val('rate') !== null
      ? `${display(val('rate'))}${rateUnit ? ` ${display(rateUnit)}` : ''}`
      : val('source_rate', 'original_rate'))
  const priceUnit = Object.prototype.hasOwnProperty.call(card.client_fields, 'final_rate') ? '%' : rateUnit
  const rawColor = val('traffic_light', 'signal', 'color')
  const color =
    typeof rawColor === 'string'
      ? (({ green: 'зелёный', yellow: 'жёлтый', red: 'красный' } as Record<string, string>)[rawColor] ?? rawColor)
      : rawColor
  const documents = Array.isArray(card.documents) ? card.documents : []
  return (
    <details open={open}>
      <summary>Просмотреть карточку</summary>
      <dl className="trading-details">
        <div>
          <dt>Компания</dt>
          <dd>{card.company}</dd>
        </div>
        <div>
          <dt>ИНН</dt>
          <dd>
            {display(card.inn)} · {identityStatus}
          </dd>
        </div>
        <div>
          <dt>Происхождение решения по ИНН</dt>
          <dd>
            {identityKind} · источник: {display(identity.source)} · дата: {display(identity.at)} · основание:{' '}
            {display(identity.reason)}
          </dd>
        </div>
        <div>
          <dt>Источник</dt>
          <dd>
            {card.source_chat} ·{' '}
            {card.source_platform === 'telegram'
              ? 'Telegram'
              : card.source_platform === 'whatsapp'
                ? 'WhatsApp'
                : 'Мессенджер не указан'}
          </dd>
        </div>
        <div>
          <dt>Дата</dt>
          <dd>{card.date}</dd>
        </div>
        <div>
          <dt>Тип</dt>
          <dd>{card.offer_type === 'invoice' ? 'Оплата счёта' : 'Компания'}</dd>
        </div>
        <div>
          <dt>Назначение для клиента</dt>
          <dd>
            {display(
              field(
                'subject',
                card.terms.purpose ??
                  card.terms.purposes ??
                  card.terms.assignment ??
                  card.terms.category ??
                  invoice.subject,
              ),
            )}
          </dd>
        </div>
        <div>
          <dt>Исходная ставка</dt>
          <dd>{display(sourceRate)}</dd>
        </div>
        <div>
          <dt>Цена для клиента</dt>
          <dd>
            {display(finalRate)}
            {finalRate !== null && finalRate !== undefined && finalRate !== '' && priceUnit
              ? ` ${display(priceUnit)}`
              : ''}
          </dd>
        </div>
        <div>
          <dt>Наценка, п.п.</dt>
          <dd>{display(card.markup)}</dd>
        </div>
        <div>
          <dt>Выдача</dt>
          <dd>
            {display(
              field(
                'delivery',
                card.terms.delivery ??
                  card.terms.delivery_time ??
                  card.terms.duration_text ??
                  card.terms.duration ??
                  card.terms.term,
              ),
            )}
          </dd>
        </div>
        <div>
          <dt>Условия</dt>
          <dd>{display(val('conditions', 'notes'))}</dd>
        </div>
        <div>
          <dt>Ограничения</dt>
          <dd>{display(val('restrictions'))}</dd>
        </div>
        <div>
          <dt>Тип и основание ставки</dt>
          <dd>
            {display(val('rate_type'))} / {display(val('rate_basis'))}
          </dd>
        </div>
        <div>
          <dt>Товарные группы</dt>
          <dd>
            {display(card.terms.groups)}
            {card.groups_stale === true && ' — требуют повторного подтверждения'}
          </dd>
        </div>
        <div>
          <dt>Светофор</dt>
          <dd>
            {display(color)} · основание: {display(val('traffic_light_source', 'signal_source', 'color_source'))} ·
            дата: {display(val('color_date'))}
          </dd>
        </div>
        <div>
          <dt>Документы предложения</dt>
          <dd>{documents.length ? `Указано документов: ${documents.length}` : 'Не указаны'}</dd>
        </div>
        <div>
          <dt>НДС и оплата в исходных условиях</dt>
          <dd>
            {display(val('vat'))} / {display(val('payment'))}
          </dd>
        </div>
        <div>
          <dt>БИК</dt>
          <dd>{display(card.client_fields.bik)}</dd>
        </div>
        <div>
          <dt>Расчётный счёт</dt>
          <dd>{display(card.client_fields.account)}</dd>
        </div>
        <div>
          <dt>Комментарий для клиента</dt>
          <dd className="trading-text">{display(comment.text)}</dd>
        </div>
        <div>
          <dt>НДС предложения</dt>
          <dd>{vat.status === 'conflict' ? 'Есть расхождение' : display(vat.value)}</dd>
        </div>
        <div>
          <dt>НДС компании</dt>
          <dd>
            {companyVat.conflict === true ? 'Есть расхождение' : display(companyVat.value)}
            {Array.isArray(companyVat.records) && companyVat.records.length > 0 && (
              <ul>
                {companyVat.records.map((value, index) => {
                  const record = object(value)
                  return (
                    <li key={index}>
                      {display(record.value)} · источник: {display(record.source)} · дата: {display(record.date)} ·
                      статус: {display(record.status)}
                    </li>
                  )
                })}
              </ul>
            )}
          </dd>
        </div>
        {card.offer_type === 'invoice' && (
          <>
            <div>
              <dt>ID счёта в реестре</dt>
              <dd>{display(invoice.id)}</dd>
            </div>
            <div>
              <dt>Номер счёта</dt>
              <dd>{display(invoice.number)}</dd>
            </div>
            <div>
              <dt>Сумма счёта</dt>
              <dd>
                {display(invoice.amount)} · валюта: {display(invoice.currency)}
              </dd>
            </div>
            <div>
              <dt>Дата счёта</dt>
              <dd>{display(invoice.date)}</dd>
            </div>
            <div>
              <dt>Оплатить до</dt>
              <dd>{display(invoice.due_date)}</dd>
            </div>
            <div>
              <dt>Предмет счёта</dt>
              <dd>{display(invoice.subject)}</dd>
            </div>
            <div>
              <dt>НДС счёта</dt>
              <dd>{display(invoice.vat)}</dd>
            </div>
            <div>
              <dt>Описание счёта</dt>
              <dd>{display(invoice.description)}</dd>
            </div>
            <div>
              <dt>Происхождение сведений счёта</dt>
              <dd>
                {Object.keys(object(invoice.field_provenance)).length === 0
                  ? 'Не указано'
                  : Object.entries(object(invoice.field_provenance)).map(([name, value]) => {
                      const proof = object(value)
                      const labels: Record<string, string> = {
                        number: 'Номер',
                        date: 'Дата',
                        amount: 'Сумма',
                        currency: 'Валюта',
                        due_date: 'Срок оплаты',
                        subject: 'Предмет',
                        vat: 'НДС',
                        description: 'Описание',
                      }
                      return labels[name] ? (
                        <p key={name}>
                          {labels[name]}: документ {display(proof.document_id)}, запись оператора:{' '}
                          {display(proof.operator_text)}
                        </p>
                      ) : null
                    })}
              </dd>
            </div>
            <div>
              <dt>Расхождения счёта</dt>
              <dd>
                {Array.isArray(invoice.discrepancies) && invoice.discrepancies.length
                  ? invoice.discrepancies.map((x) => display(x)).join('; ')
                  : 'Не указаны'}
              </dd>
            </div>
          </>
        )}
        {publicText.stale === true && (
          <div>
            <dt>Текст для клиента</dt>
            <dd>Сохранённый текст может устареть; проверьте его перед использованием.</dd>
          </div>
        )}
        {typeof publicText.preview === 'string' && (
          <div>
            <dt>Текст для клиента</dt>
            <dd className="trading-text">
              {publicText.revision == null && <strong>Заготовка текста — проверьте. </strong>}
              {publicText.preview}
            </dd>
          </div>
        )}
      </dl>
    </details>
  )
}
