// Characterization (step 0 of the Trading refactor): the EXACT sessionStorage key strings.
// The identity below needs URL-encoding, so a key built with a different encoding, separator or
// prefix is caught. The expected strings are written out literally on purpose; do not compute them.
//
//   account  'acc/1 ä' -> acc%2F1%20%C3%A4        user 'u:2' -> u%3A2        OWNER = acc%2F1%20%C3%A4:u%3A2
//
// Key owners differ by component on purpose (a repeated send from the history keeps its own snapshot, separate from
// the first record in the queue, so it does not replace the first event; ТЗ-ЛОКАЛЬНЫЙ-ВЕБ §14.1):
//   - CreateOffer, CardEditor, PublicTextEditor, DocumentUpload, Lifecycle, RecipientQueue (-> ChatManagement,
//     TransferPreparation, TransferConfirmation inside it) use OWNER.
//   - TradingPage passes `trading-create-draft-v2:OWNER` as the owner of TransferHistory (and the
//     TransferConfirmation of its repeat form), of RegistryReview and of SourcePreview.
import { webcrypto } from 'node:crypto'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClientProvider } from '@tanstack/react-query'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'
import { createStorageKeys } from './model/storageKeys'
import { CreateOffer } from './ui/CreateOffer'
import { DocumentUpload } from './ui/DocumentUpload'
import { Lifecycle } from './ui/Lifecycle'
import { OfferCard } from './ui/OfferCard'
import { PublicTextEditor } from './ui/PublicTextEditor'
import { RecipientQueue } from './ui/RecipientQueue'
import { TradingPage } from './pages/TradingPage'

const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('@/core/api/apiClient', () => ({ apiClient: api }))
vi.mock('@/core/auth/useAuth', () => ({ useAuth: () => ({ user: { clientAccountId: 'acc/1 ä', userId: 'u:2' } }) }))

const PAGE_OWNER = 'trading-create-draft-v2:acc%2F1%20%C3%A4:u%3A2'
const date = '2026-11-20'
const stored = () => Object.keys(sessionStorage).sort()
const lost = { kind: 'network' }
const client = () => createPortalQueryClient()
const withClient = (node: React.ReactNode) =>
  render(<QueryClientProvider client={client()}>{node}</QueryClientProvider>)

const card = {
  term_id: 1,
  company_id: 10,
  source_chat_id: 3,
  message_id: 4,
  company: 'Компания',
  inn: null,
  source_chat: 'Источник',
  date,
  offer_type: 'company',
  terms: {},
  client_fields: { bik: '043601607', account: '40702810154400007376' },
  unknown: [],
  match: 'full',
  version: 'card-v1',
  invoice: null,
  public_text: { revision: 1, stale: false, text: 'Исходный текст', preview: 'Предпросмотр', warnings: [] },
  client_comment: { revision: 2, text: '' },
  operator_review: { revision: null, accepted: false },
  documents: [{ id: 3, name: 'Файл.pdf', intact: true, status: 'unverified', share_selected: false, share_url: null }],
  company_documents: [],
}
const second = { ...card, term_id: 2, company_id: 20, message_id: 5, company: 'Вторая', client_fields: {} }
const task = {
  id: 11,
  term_id: 1,
  company_id: 10,
  source_chat_id: 3,
  message_id: 4,
  company: 'Компания',
  inn: null,
  source_chat: 'Источник',
  date,
  offer_type: 'company',
  terms: {},
  status: 'pending',
  reasons: [],
  version: 'task-v1',
}
const counts = { pending: 2, review: 0, sent: 0, excluded: 0, withdrawn: 0 }
const block = {
  id: 9,
  version: 'block-v1',
  chat_id: 7,
  date,
  stale: false,
  text: 'Текст блока',
  task_ids: [11],
  items: [{ id: 11, version: 'task-v1', company: 'Компания' }],
  documents: [],
  document_candidates: [],
  warnings: [],
}
const send = {
  id: 5,
  block_id: 9,
  term_id: 1,
  document_id: null,
  actual_text: null,
  actual_time: null,
  recorded_at: date,
  corrections: [],
}
const preview = { text: 'Общий текст', term_ids: [1], warnings: [] }

function answer(url: string) {
  const data = url.endsWith('/chats')
    ? {
        chats: [{ id: 7, name: 'Получатель', recipient: true, hidden: false, platform: 'telegram', counts }],
        past_dates: [],
      }
    : url.endsWith('/tasks')
      ? {
          tasks: [task, { ...task, id: 12, term_id: 2, company_id: 20, message_id: 5, company: 'Вторая' }],
          coverage: 'Покрытие',
        }
      : url.endsWith('/history')
        ? { sends: [send] }
        : url.includes('/blocks/')
          ? block
          : url.includes('chat-directory')
            ? { chats: [{ id: 2, name: 'Источник', hidden: false, recipient: false, platform: 'telegram' }] }
            : url.includes('/sources')
              ? { sources: [] }
              : url.includes('/product-groups')
                ? { groups: [] }
                : url.includes('/vat-options')
                  ? { values: ['не указан'] }
                  : url.includes('/review')
                    ? { items: [], documents: [], requests: [], document_issues: [] }
                    : { results: [card, second], coverage_warning: 'История неполная' }
  return Promise.resolve({ data })
}
afterEach(() => {
  vi.useRealTimers()
})
beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date('2026-11-20T12:00:00'))
  sessionStorage.clear()
  api.get.mockReset()
  api.post.mockReset()
  api.get.mockImplementation(answer)
  Object.defineProperty(crypto, 'subtle', { value: webcrypto.subtle, configurable: true })
  Object.defineProperty(navigator, 'clipboard', {
    configurable: true,
    value: { writeText: vi.fn().mockResolvedValue(undefined) },
  })
})

test('createStorageKeys returns exactly these strings', () => {
  expect(createStorageKeys('acc/1 ä', 'u:2')).toEqual({
    pending: 'trading-create-pending-v2:acc%2F1%20%C3%A4:u%3A2',
    draft: 'trading-create-draft-v2:acc%2F1%20%C3%A4:u%3A2',
    result: 'trading-create-result-v2:acc%2F1%20%C3%A4:u%3A2',
    attachments: 'trading-create-attachments-v1:acc%2F1%20%C3%A4:u%3A2',
    attachmentResultPrefix: 'trading-create-attachment-result-v1:acc%2F1%20%C3%A4:u%3A2:',
  })
  expect(createStorageKeys('a', 'u')).toEqual({
    pending: 'trading-create-pending-v2:a:u',
    draft: 'trading-create-draft-v2:a:u',
    result: 'trading-create-result-v2:a:u',
    attachments: 'trading-create-attachments-v1:a:u',
    attachmentResultPrefix: 'trading-create-attachment-result-v1:a:u:',
  })
})

describe('create offer', () => {
  const mount = () => withClient(<CreateOffer date={date} onCreated={vi.fn()} />)
  async function fill() {
    await screen.findByRole('option', { name: 'Источник' })
    await userEvent.selectOptions(screen.getByLabelText('Тип предложения'), 'company')
    await userEvent.selectOptions(screen.getByLabelText('Чат-источник'), '2')
    await userEvent.type(screen.getByLabelText('Название компании'), 'Пример')
  }
  const file = new File(['abc'], 'Файл.txt', { type: 'text/plain' })
  const item = { ...card, term_id: 10, company: 'Пример', invoice: null }
  test('unknown outcome with files leaves draft, pending and attachment-intent keys', async () => {
    api.post.mockRejectedValue(lost)
    mount()
    await fill()
    await userEvent.upload(screen.getByLabelText('Файлы при создании'), file)
    await userEvent.click(screen.getByRole('button', { name: 'Создать предложение' }))
    await screen.findByRole('button', { name: 'Повторить создание' })
    expect(stored()).toEqual([
      'trading-create-attachments-v1:acc%2F1%20%C3%A4:u%3A2',
      'trading-create-draft-v2:acc%2F1%20%C3%A4:u%3A2',
      'trading-create-pending-v2:acc%2F1%20%C3%A4:u%3A2',
    ])
  })
  test('a confirmed create with files leaves result, attachment result and upload keys that the page reads', async () => {
    api.post.mockImplementation((url: string) =>
      Promise.resolve({
        data: url.endsWith('/offers/create')
          ? { item, term_id: 10, invoice_id: null, duplicate: false }
          : { version: 'v2', documents: [{ document_id: 5, status: 'unverified' }] },
      }),
    )
    const view = mount()
    await fill()
    await userEvent.upload(screen.getByLabelText('Файлы при создании'), file)
    await userEvent.click(screen.getByRole('button', { name: 'Создать предложение' }))
    await screen.findByText(/Загрузка подтверждена сервером/)
    expect(stored()).toEqual([
      'trading-create-attachment-result-v1:acc%2F1%20%C3%A4:u%3A2:10',
      'trading-create-result-v2:acc%2F1%20%C3%A4:u%3A2',
      'trading-upload-v1:acc%2F1%20%C3%A4:u%3A2:2026-11-20:10',
    ])
    view.unmount()
    withClient(<TradingPage />)
    expect(screen.getByRole('heading', { name: 'Предложение создано: Пример' })).toBeInTheDocument()
    expect(screen.getByText('Файл.txt · 3 байт')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Сверил выбранные файлы и продолжить' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Новое предложение' })).toBeDisabled()
  })
})

test('offer card and card editor share the key trading-card-draft-v1:OWNER:date:term', async () => {
  withClient(
    <ul>
      <OfferCard card={card} onSaved={vi.fn()} onUpdated={vi.fn()} />
    </ul>,
  )
  const summary = screen.getByText('Компания', { selector: 'strong' }).closest('summary')!
  expect(summary).toHaveTextContent('Ключ счёта: сошёлся')
  await userEvent.click(summary)
  const bik = screen.getByLabelText('БИК')
  await userEvent.clear(bik)
  await userEvent.type(bik, '043601608')
  expect(stored()).toEqual(['trading-card-draft-v1:acc%2F1%20%C3%A4:u%3A2:2026-11-20:1'])
  expect(summary).toHaveTextContent('Ключ счёта: не сошёлся')
})

test('public text editor key is trading-public-text-v1:OWNER:date:term', async () => {
  withClient(<PublicTextEditor card={card} onSaved={vi.fn()} />)
  await userEvent.click(screen.getByText('Редактировать текст для клиента'))
  await userEvent.type(screen.getByLabelText('Текст для клиента'), ' правка')
  expect(stored()).toEqual(['trading-public-text-v1:acc%2F1%20%C3%A4:u%3A2:2026-11-20:1'])
})

describe('document upload', () => {
  const mount = () => render(<DocumentUpload card={card} onUpdated={vi.fn()} />)
  test('upload attempt key is trading-upload-v1:OWNER:date:term', async () => {
    api.post.mockRejectedValue(lost)
    mount()
    await userEvent.upload(screen.getByLabelText('Файлы компании'), new File(['abc'], 'Файл.txt'))
    await userEvent.click(screen.getByRole('button', { name: 'Загрузить файлы' }))
    await screen.findByText(/Результат загрузки не подтверждён/)
    expect(stored()).toEqual(['trading-upload-v1:acc%2F1%20%C3%A4:u%3A2:2026-11-20:1'])
  })
  test('share attempt key is the upload key with :share', async () => {
    api.post.mockRejectedValue(lost)
    mount()
    await userEvent.click(screen.getByRole('checkbox', { name: 'Для отправки: Файл.pdf' }))
    await screen.findByText(/Результат изменения отметки не подтверждён/)
    expect(stored()).toEqual(['trading-upload-v1:acc%2F1%20%C3%A4:u%3A2:2026-11-20:1:share'])
  })
  test('a lifecycle intent under trading-lifecycle-v1:OWNER blocks uploading', async () => {
    sessionStorage.setItem('trading-lifecycle-v1:acc%2F1%20%C3%A4:u%3A2', '{}')
    mount()
    await userEvent.upload(screen.getByLabelText('Файлы компании'), new File(['abc'], 'Файл.txt'))
    expect(screen.getByRole('checkbox', { name: 'Для отправки: Файл.pdf' })).toBeDisabled()
    await userEvent.click(screen.getByRole('button', { name: 'Загрузить файлы' }))
    expect(api.post).not.toHaveBeenCalled()
    expect(stored()).toEqual(['trading-lifecycle-v1:acc%2F1%20%C3%A4:u%3A2'])
  })
})

describe('lifecycle', () => {
  const selected = { ...card, operator_review: { revision: 7 } }
  const mount = () => render(<Lifecycle date={date} selected={selected} onClear={vi.fn()} onUpdated={vi.fn()} />)
  test('the intent key is trading-lifecycle-v1:OWNER', async () => {
    api.post.mockRejectedValue(lost)
    mount()
    await userEvent.type(screen.getByLabelText('Причина'), 'Причина')
    await userEvent.click(screen.getByRole('button', { name: 'Подтвердить снятие' }))
    await screen.findByText(/Результат не подтверждён/)
    expect(stored()).toEqual(['trading-lifecycle-v1:acc%2F1%20%C3%A4:u%3A2'])
  })
  test.each([
    [
      'trading-card-draft-v1:acc%2F1%20%C3%A4:u%3A2:2026-11-20:1',
      JSON.stringify({
        fields: { subject: 'Новое' },
        base: { version: 'card-v1', public_revision: 1, comment_revision: 2, review_revision: null },
        blocked: false,
      }),
    ],
    ['trading-public-text-v1:acc%2F1%20%C3%A4:u%3A2:2026-11-20:1', '{}'],
    ['trading-upload-v1:acc%2F1%20%C3%A4:u%3A2:2026-11-20:1', '{}'],
    ['trading-upload-v1:acc%2F1%20%C3%A4:u%3A2:2026-11-20:1:share', '{}'],
  ])('a draft under %s blocks withdrawal', async (name, value) => {
    sessionStorage.setItem(name, value)
    mount()
    await userEvent.type(screen.getByLabelText('Причина'), 'Причина')
    await userEvent.click(screen.getByRole('button', { name: 'Подтвердить снятие' }))
    expect(screen.getByText(/Сначала сохраните или отмените изменения карточки/)).toBeInTheDocument()
    expect(api.post).not.toHaveBeenCalled()
  })
})

describe('recipient queue (owner OWNER)', () => {
  async function chooseTask() {
    withClient(<RecipientQueue initialDate={date} />)
    await userEvent.click(await screen.findByRole('button', { name: 'Получатель' }))
    const checkbox = await screen.findByRole('checkbox', { name: /Выбрать задачу Компания/ })
    await userEvent.click(checkbox)
    return screen.getByText('Подготовка текста').closest('section')!
  }
  test('chat management key is trading-chat-management-v1:OWNER', async () => {
    api.post.mockRejectedValue(lost)
    withClient(<RecipientQueue initialDate={date} />)
    await userEvent.click(await screen.findByRole('button', { name: 'Управление чатами' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Скрыть чат: Источник' }))
    await screen.findByText(/Результат не подтверждён/)
    expect(stored()).toEqual(['trading-chat-management-v1:acc%2F1%20%C3%A4:u%3A2'])
  })
  test('block preparation, confirmation snapshot and confirmation draft keys', async () => {
    api.post.mockImplementation((url: string) =>
      url.endsWith('/blocks') ? Promise.resolve({ data: block }) : Promise.reject(lost),
    )
    await chooseTask()
    await userEvent.click(screen.getByRole('button', { name: 'Подготовить блок' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Проверить блок' }))
    await userEvent.type(await screen.findByLabelText('Фактическое время, если известно'), '15:30')
    expect(stored()).toEqual([
      'trading-confirm-v1:acc%2F1%20%C3%A4:u%3A2:9:draft',
      'trading-prepare-v1:acc%2F1%20%C3%A4:u%3A2',
    ])
    await userEvent.click(screen.getByRole('button', { name: 'Записать факт передачи' }))
    await screen.findByText(/Результат записи неизвестен/)
    expect(stored()).toEqual([
      'trading-confirm-v1:acc%2F1%20%C3%A4:u%3A2:9',
      'trading-confirm-v1:acc%2F1%20%C3%A4:u%3A2:9:draft',
      'trading-prepare-v1:acc%2F1%20%C3%A4:u%3A2',
    ])
    expect(screen.getByRole('button', { name: 'Закрыть проверенный блок' })).toBeDisabled()
  })
  test('acknowledging an unknown block leaves the unresolved archive and the needs-refresh marker', async () => {
    api.post.mockRejectedValue(lost)
    await chooseTask()
    await userEvent.click(screen.getByRole('button', { name: 'Подготовить блок' }))
    await screen.findByText(/Результат подготовки не подтверждён/)
    expect(stored()).toEqual(['trading-prepare-v1:acc%2F1%20%C3%A4:u%3A2'])
    await userEvent.click(screen.getByRole('button', { name: 'Признать неизвестный исход и завершить попытку' }))
    expect(stored()).toEqual([
      'trading-prepare-v1:acc%2F1%20%C3%A4:u%3A2:needs-refresh',
      'trading-prepare-v1:acc%2F1%20%C3%A4:u%3A2:unresolved',
    ])
  })
  test('queue common text keys: :text, :text:context and, for another selection, :text:other', async () => {
    api.post.mockResolvedValue({ data: { text: 'Общий текст', term_ids: [1], warnings: [] } })
    const prep = await chooseTask()
    await userEvent.click(within(prep).getByRole('button', { name: 'Общий предпросмотр' }))
    expect(await screen.findByLabelText('Текст предпросмотра')).toHaveValue('Общий текст')
    expect(stored()).toEqual([
      'trading-prepare-v1:acc%2F1%20%C3%A4:u%3A2:text',
      'trading-prepare-v1:acc%2F1%20%C3%A4:u%3A2:text:context',
    ])
    await userEvent.click(screen.getByRole('checkbox', { name: /Выбрать задачу Вторая/ }))
    api.post.mockResolvedValue({ data: { text: 'Другой текст', term_ids: [1, 2], warnings: [] } })
    await userEvent.click(within(prep).getByRole('button', { name: 'Общий предпросмотр' }))
    await waitFor(() => expect(screen.getByLabelText('Текст предпросмотра')).toHaveValue('Другой текст'))
    expect(stored()).toEqual([
      'trading-prepare-v1:acc%2F1%20%C3%A4:u%3A2:text',
      'trading-prepare-v1:acc%2F1%20%C3%A4:u%3A2:text:context',
      'trading-prepare-v1:acc%2F1%20%C3%A4:u%3A2:text:other',
    ])
  })
})

describe('trading page (owner trading-create-draft-v2:OWNER)', () => {
  test('history: correction attempt and its draft', async () => {
    api.post.mockRejectedValue(lost)
    withClient(<TradingPage />)
    await userEvent.click(screen.getByRole('button', { name: 'История' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Исправить запись № 5' }))
    await userEvent.type(screen.getByLabelText('Причина исправления'), 'Ошибка')
    expect(stored()).toEqual([`trading-correction-v1:${PAGE_OWNER}:draft:5`])
    await userEvent.click(screen.getByRole('button', { name: 'Сохранить исправление' }))
    await screen.findByText(/Результат исправления не подтверждён/)
    expect(stored()).toEqual([`trading-correction-v1:${PAGE_OWNER}`, `trading-correction-v1:${PAGE_OWNER}:draft:5`])
  })
  test('history: repeat block id and repeat confirmation keys', async () => {
    api.post.mockRejectedValue(lost)
    withClient(<TradingPage />)
    await userEvent.click(screen.getByRole('button', { name: 'История' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Записать повторную передачу блока № 9' }))
    await userEvent.click(await screen.findByRole('checkbox', { name: 'Компания' }))
    expect(stored()).toEqual([`trading-confirm-v1:${PAGE_OWNER}:9:draft`, `trading-repeat-block-v1:${PAGE_OWNER}`])
    await userEvent.click(screen.getByRole('checkbox', { name: /Подтверждаю отдельную повторную/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Записать факт передачи' }))
    await screen.findByText(/Результат записи неизвестен/)
    expect(stored()).toEqual([
      `trading-confirm-v1:${PAGE_OWNER}:9`,
      `trading-confirm-v1:${PAGE_OWNER}:9:draft`,
      `trading-repeat-block-v1:${PAGE_OWNER}`,
    ])
    expect(screen.getByRole('button', { name: 'Закрыть повтор' })).toBeDisabled()
  })
  test('source common text keys: trading-common-text-v1, :context and :other', async () => {
    api.post.mockResolvedValue({ data: preview })
    withClient(<TradingPage />)
    await userEvent.click(await screen.findByRole('checkbox', { name: 'Выбрать предложение Компания, вариант 1' }))
    await userEvent.click(screen.getByRole('button', { name: 'Общий предпросмотр без получателя' }))
    expect(await screen.findByLabelText('Общий текст')).toHaveValue('Общий текст')
    expect(stored()).toEqual([`trading-common-text-v1:${PAGE_OWNER}`, `trading-common-text-v1:${PAGE_OWNER}:context`])
    await userEvent.click(screen.getByRole('button', { name: 'Закрыть' }))
    await userEvent.click(screen.getByRole('checkbox', { name: 'Выбрать предложение Вторая, вариант 2' }))
    api.post.mockResolvedValue({ data: { text: 'Другой', term_ids: [1, 2], warnings: [] } })
    await userEvent.click(screen.getByRole('button', { name: 'Общий предпросмотр без получателя' }))
    await waitFor(() => expect(screen.getByLabelText('Общий текст')).toHaveValue('Другой'))
    expect(stored()).toEqual([
      `trading-common-text-v1:${PAGE_OWNER}`,
      `trading-common-text-v1:${PAGE_OWNER}:context`,
      `trading-common-text-v1:${PAGE_OWNER}:other`,
    ])
  })
  test.each([
    'trading-card-draft-v1:acc%2F1%20%C3%A4:u%3A2:2026-11-20:1',
    'trading-public-text-v1:acc%2F1%20%C3%A4:u%3A2:2026-11-20:1',
    'trading-upload-v1:acc%2F1%20%C3%A4:u%3A2:2026-11-20:1',
  ])('refreshing the list is refused while %s exists', async (name) => {
    sessionStorage.setItem(name, '{')
    withClient(<TradingPage />)
    await screen.findByText('Компания', { selector: 'strong' })
    const searches = api.get.mock.calls.filter(([url]) => String(url).includes('/search')).length
    await userEvent.click(screen.getByRole('button', { name: 'Обновить предложения' }))
    expect(screen.getByText(/Сохраните или завершите работу с черновиками карточек/)).toBeInTheDocument()
    expect(api.get.mock.calls.filter(([url]) => String(url).includes('/search')).length).toBe(searches)
  })
  test('a lifecycle intent under trading-lifecycle-v1:OWNER disables editing of every card on the page', async () => {
    sessionStorage.setItem('trading-lifecycle-v1:acc%2F1%20%C3%A4:u%3A2', '{}')
    withClient(<TradingPage />)
    await userEvent.click((await screen.findByText('Компания', { selector: 'strong' })).closest('summary')!)
    expect(screen.getAllByLabelText('Название компании')[0]).toBeDisabled()
  })
  test('create form keys are shared with the page: pending status, result and attachments', async () => {
    api.post.mockRejectedValue(lost)
    withClient(<TradingPage />)
    await userEvent.click(await screen.findByRole('button', { name: 'Новое предложение' }))
    const form = screen.getByRole('heading', { name: 'Новое предложение' }).closest('section')!
    await within(form).findByRole('option', { name: 'Источник' })
    await userEvent.selectOptions(within(form).getByLabelText('Тип предложения'), 'company')
    await userEvent.selectOptions(within(form).getByLabelText('Чат-источник'), '2')
    await userEvent.type(within(form).getByLabelText('Название компании'), 'Пример')
    await userEvent.click(within(form).getByRole('button', { name: 'Создать предложение' }))
    await within(form).findByRole('alert')
    await userEvent.click(within(form).getByRole('button', { name: 'Закрыть форму создания' }))
    expect(screen.getByText(/Есть незавершённая попытка создания предложения/)).toBeInTheDocument()
    expect(stored()).toEqual([
      'trading-create-draft-v2:acc%2F1%20%C3%A4:u%3A2',
      'trading-create-pending-v2:acc%2F1%20%C3%A4:u%3A2',
    ])
  })
})
