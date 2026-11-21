// Characterization (step 0 of the Trading refactor): records how the Trading windows behave TODAY.
// - create-offer window and chat-management window are plain `div`s: no dialog role, no Escape,
//   no backdrop close, no focus trap, no focus restore.
// - the common-text window in TransferPreparation is the only one with a real dialog contract.
// - the withdrawn-offers panel in Lifecycle is a non-modal section.
// If a later step changes any of these on purpose, the corresponding test must be changed explicitly.
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClientProvider } from '@tanstack/react-query'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'
import { Lifecycle } from './Lifecycle'
import { SourcePreview } from './TransferPreparation'
import { TradingPage } from './TradingPage'

const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('@/core/api/apiClient', () => ({ apiClient: api }))
vi.mock('@/core/auth/useAuth', () => ({ useAuth: () => ({ user: { clientAccountId: 'a', userId: 'u' } }) }))

const date = '2026-11-20'
const card = {
  term_id: 1,
  company: 'Компания',
  inn: null,
  source_chat: 'Источник',
  date,
  offer_type: 'company',
  terms: {},
  client_fields: {},
  unknown: [],
  match: 'full',
  version: 'card-v1',
  public_text: { revision: 5, stale: false },
  client_comment: { revision: 6, text: '' },
  operator_review: { revision: null, accepted: false },
  documents: [],
  company_documents: [],
}
const counts = { pending: 0, review: 0, sent: 0, excluded: 0, withdrawn: 0 }
const overview = {
  chats: [{ id: 7, name: 'Получатель', recipient: true, hidden: false, platform: 'telegram', counts }],
  past_dates: [],
}
const preview = { text: 'Текст', term_ids: [1], warnings: [] }

function answer(url: string) {
  return Promise.resolve({
    data: url.includes('/chat-directory')
      ? { chats: [{ id: 2, name: 'Источник', hidden: false, recipient: true, platform: 'telegram' }] }
      : url.includes('/sources')
        ? { sources: [] }
        : url.includes('/product-groups')
          ? { groups: [] }
          : url.includes('/vat-options')
            ? { values: ['не указан'] }
            : url.includes('/withdrawn')
              ? { items: [] }
              : url.endsWith('/chats')
                ? overview
                : url.endsWith('/tasks')
                  ? { tasks: [], coverage: 'История неполна' }
                  : { results: [card], coverage_warning: 'История неполная' },
  })
}
function mountPage() {
  return render(
    <QueryClientProvider client={createPortalQueryClient()}>
      <TradingPage />
    </QueryClientProvider>,
  )
}
afterEach(() => {
  vi.useRealTimers()
})
beforeEach(() => {
  // Only Date is pinned (as in TradingPage.test): the page's default date must equal the fixture date.
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date('2026-11-20T12:00:00'))
  sessionStorage.clear()
  api.get.mockReset()
  api.post.mockReset()
  api.get.mockImplementation(answer)
  Object.defineProperty(navigator, 'clipboard', {
    configurable: true,
    value: { writeText: vi.fn().mockResolvedValue(undefined) },
  })
})

describe('create-offer window (TradingPage) (текущее поведение; намеренно меняется на шаге 5 ТЗ)', () => {
  async function open() {
    mountPage()
    await userEvent.click(await screen.findByRole('button', { name: 'Новое предложение' }))
    const form = screen.getByRole('heading', { name: 'Новое предложение' }).closest('section')!
    await within(form).findByRole('option', { name: 'Источник' })
    return form
  }
  test('is not exposed as a dialog and receives no initial focus (текущее поведение; намеренно меняется на шаге 5 ТЗ)', async () => {
    const form = await open()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(form.closest('.create-offer-dialog')).not.toBeNull()
    expect(form.contains(document.activeElement)).toBe(false)
    expect(document.body.style.overflow).toBe('')
  })
  test('Escape and a click on the backdrop do not close it (текущее поведение; намеренно меняется на шаге 5 ТЗ)', async () => {
    const form = await open()
    await userEvent.type(within(form).getByLabelText('Название компании'), 'Остаётся')
    await userEvent.keyboard('{Escape}')
    expect(screen.getByRole('heading', { name: 'Новое предложение' })).toBeInTheDocument()
    fireEvent.keyDown(window, { key: 'Escape' })
    fireEvent.mouseDown(form.closest('.create-offer-backdrop')!)
    await userEvent.click(form.closest('.create-offer-backdrop')!)
    expect(screen.getByRole('heading', { name: 'Новое предложение' })).toBeInTheDocument()
    expect(within(form).getByLabelText('Название компании')).toHaveValue('Остаётся')
  })
  test('Tab is not trapped: focus leaves the window from its last control (текущее поведение; намеренно меняется на шаге 5 ТЗ)', async () => {
    const form = await open()
    const submit = within(form).getByRole('button', { name: 'Создать предложение' })
    submit.focus()
    await userEvent.tab()
    expect(document.activeElement).not.toBe(submit)
    expect(form.contains(document.activeElement)).toBe(false)
    await userEvent.tab({ shift: true })
    expect(document.activeElement).toBe(submit)
    within(form).getByRole('button', { name: 'Закрыть форму создания' }).focus()
    await userEvent.tab({ shift: true })
    expect(form.contains(document.activeElement)).toBe(false)
  })
  test('the explicit close button closes it, keeps the draft and returns no focus to the trigger (текущее поведение; намеренно меняется на шаге 5 ТЗ)', async () => {
    const form = await open()
    await userEvent.type(within(form).getByLabelText('Название компании'), 'Сохранить')
    await userEvent.click(within(form).getByRole('button', { name: 'Закрыть форму создания' }))
    expect(screen.queryByRole('heading', { name: 'Новое предложение' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Новое предложение' })).not.toHaveFocus()
    expect(document.body).toHaveFocus()
    expect(sessionStorage.getItem('trading-create-draft-v2:a:u')).toContain('Сохранить')
  })
  test('closing is still allowed while the create request is in flight, and the result arrives later', async () => {
    let finish!: (value: unknown) => void
    api.post.mockImplementation(
      () =>
        new Promise((resolve) => {
          finish = resolve
        }),
    )
    const form = await open()
    await userEvent.selectOptions(within(form).getByLabelText('Тип предложения'), 'company')
    await userEvent.selectOptions(within(form).getByLabelText('Чат-источник'), '2')
    await userEvent.type(within(form).getByLabelText('Название компании'), 'Компания')
    await userEvent.click(within(form).getByRole('button', { name: 'Создать предложение' }))
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1))
    expect(within(form).getByRole('button', { name: 'Закрыть форму создания' })).toBeEnabled()
    await userEvent.click(within(form).getByRole('button', { name: 'Закрыть форму создания' }))
    expect(screen.queryByRole('heading', { name: 'Новое предложение' })).not.toBeInTheDocument()
    expect(sessionStorage.getItem('trading-create-pending-v2:a:u')).not.toBeNull()
    expect(screen.getByText(/Есть незавершённая попытка создания предложения/)).toBeInTheDocument()
    finish({ data: { item: { ...card, invoice: null }, term_id: 1, invoice_id: null, duplicate: false } })
    expect(await screen.findByRole('heading', { name: 'Предложение создано: Компания' })).toBeInTheDocument()
    expect(sessionStorage.getItem('trading-create-pending-v2:a:u')).toBeNull()
  })
})

describe('chat-management window (RecipientQueue) (текущее поведение; намеренно меняется на шаге 5 ТЗ)', () => {
  async function open() {
    mountPage()
    await userEvent.click(await screen.findByRole('button', { name: 'Чаты-получатели' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Управление чатами' }))
    const dialog = (await screen.findByRole('heading', { name: 'Управление чатами', level: 3 })).closest(
      '.chat-manage-dialog',
    ) as HTMLElement
    await within(dialog).findByLabelText('Название нового чата')
    return dialog
  }
  test('is not exposed as a dialog, receives no focus and does not lock page scroll (текущее поведение; намеренно меняется на шаге 5 ТЗ)', async () => {
    const dialog = await open()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(dialog.contains(document.activeElement)).toBe(false)
    expect(document.body.style.overflow).toBe('')
  })
  test('Escape and a click on the backdrop do not close it (текущее поведение; намеренно меняется на шаге 5 ТЗ)', async () => {
    const dialog = await open()
    await userEvent.keyboard('{Escape}')
    fireEvent.keyDown(window, { key: 'Escape' })
    fireEvent.mouseDown(dialog.parentElement!)
    await userEvent.click(dialog.parentElement!)
    expect(screen.getByRole('heading', { name: 'Управление чатами', level: 3 })).toBeInTheDocument()
  })
  test('Tab is not trapped (текущее поведение; намеренно меняется на шаге 5 ТЗ)', async () => {
    const dialog = await open()
    const close = within(dialog).getByRole('button', { name: 'Закрыть' })
    close.focus()
    await userEvent.tab()
    expect(dialog.contains(document.activeElement)).toBe(false)
  })
  test('both the toggle and the close button close it; no focus is restored (текущее поведение; намеренно меняется на шаге 5 ТЗ)', async () => {
    const dialog = await open()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Закрыть' }))
    expect(screen.queryByRole('heading', { name: 'Управление чатами', level: 3 })).not.toBeInTheDocument()
    expect(document.body).toHaveFocus()
    await userEvent.click(screen.getByRole('button', { name: 'Управление чатами' }))
    expect(await screen.findByRole('button', { name: 'Закрыть управление чатами' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Закрыть управление чатами' }))
    expect(screen.queryByRole('heading', { name: 'Управление чатами', level: 3 })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Управление чатами' })).toHaveFocus()
  })
  test('closing during an in-flight write keeps the lock when the window is reopened', async () => {
    let finish!: (value: unknown) => void
    api.post.mockImplementation(
      () =>
        new Promise((resolve) => {
          finish = resolve
        }),
    )
    const dialog = await open()
    await userEvent.click(await within(dialog).findByRole('button', { name: 'Скрыть чат: Источник' }))
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Закрыть' }))
    expect(screen.queryByRole('heading', { name: 'Управление чатами', level: 3 })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Управление чатами' }))
    expect(await screen.findByRole('button', { name: 'Сверить каталог чатов' })).toBeDisabled()
    finish({ data: {} })
    await waitFor(() => expect(screen.getByRole('button', { name: 'Сверить каталог чатов' })).toBeEnabled())
    expect(api.post).toHaveBeenCalledTimes(1)
  })
})

describe('common-text window (TransferPreparation SourcePreview)', () => {
  async function openDialog(active = true) {
    api.post.mockResolvedValue({ data: preview })
    const view = render(<SourcePreview owner="a:u" date={date} cards={[card]} active={active} />)
    await userEvent.click(screen.getByRole('checkbox', { name: 'Компания' }))
    const trigger = screen.getByRole('button', { name: 'Общий предпросмотр без получателя' })
    await userEvent.click(trigger)
    const dialog = await screen.findByRole('dialog', { name: 'Текст для отправки' })
    await waitFor(() => expect(screen.getByLabelText('Общий текст')).toHaveFocus())
    return { dialog, trigger, view }
  }
  test('is modal: locks page scroll while open and restores it on close', async () => {
    const { dialog } = await openDialog()
    expect(dialog).toHaveAttribute('aria-modal', 'true')
    expect(document.body.style.overflow).toBe('hidden')
    await userEvent.keyboard('{Escape}')
    expect(document.body.style.overflow).toBe('')
  })
  test('Tab wraps forward from the last control and backward from the first one', async () => {
    const { dialog } = await openDialog()
    const close = within(dialog).getByRole('button', { name: 'Закрыть окно' })
    const last = within(dialog).getByRole('button', { name: 'Перепроверить и скопировать общий текст' })
    last.focus()
    await userEvent.tab()
    expect(close).toHaveFocus()
    await userEvent.tab({ shift: true })
    expect(last).toHaveFocus()
    await userEvent.tab()
    expect(close).toHaveFocus()
    expect(dialog.contains(document.activeElement)).toBe(true)
  })
  test('focus that escaped the window is pulled back on Tab', async () => {
    const { dialog } = await openDialog()
    const outside = document.createElement('button')
    document.body.append(outside)
    outside.focus()
    await userEvent.tab()
    expect(dialog.contains(document.activeElement)).toBe(true)
    outside.remove()
  })
  test('a click on the backdrop closes it, a click inside does not', async () => {
    const { dialog, trigger } = await openDialog()
    fireEvent.mouseDown(dialog)
    expect(screen.getByRole('dialog')).toBeInTheDocument()
    fireEvent.mouseDown(dialog.parentElement!)
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(trigger).toHaveFocus()
  })
  test('Escape and backdrop are ignored while a copy request is in flight; the close controls are disabled', async () => {
    const { dialog, trigger } = await openDialog()
    let finish!: (value: unknown) => void
    api.post.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finish = resolve
        }),
    )
    await userEvent.click(within(dialog).getByRole('button', { name: 'Перепроверить и скопировать общий текст' }))
    await waitFor(() => expect(within(dialog).getByRole('button', { name: 'Закрыть окно' })).toBeDisabled())
    expect(within(dialog).getByRole('button', { name: 'Закрыть' })).toBeDisabled()
    expect(within(dialog).getByLabelText('Общий текст')).toBeDisabled()
    await userEvent.keyboard('{Escape}')
    fireEvent.mouseDown(dialog.parentElement!)
    expect(screen.getByRole('dialog')).toBeInTheDocument()
    finish({ data: preview })
    await waitFor(() => expect(within(dialog).getByRole('button', { name: 'Закрыть' })).toBeEnabled())
    expect(await within(dialog).findByText('Скопировано. Это не отправка.')).toBeInTheDocument()
    await userEvent.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(trigger).toHaveFocus()
  })
  test('leaving the source tab closes it without restoring focus requirements', async () => {
    const { view } = await openDialog()
    view.rerender(<SourcePreview owner="a:u" date={date} cards={[card]} active={false} />)
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(document.body.style.overflow).toBe('')
  })
})

describe('withdrawn-offers panel (Lifecycle)', () => {
  function mountLifecycle(selected: typeof card | null = null, day = date) {
    return render(<Lifecycle date={day} selected={selected} onClear={vi.fn()} onUpdated={vi.fn()} />)
  }
  const withdrawn = {
    term_id: 1,
    company: 'Снятая',
    inn: null,
    source_chat: 'Чат',
    date,
    version: 'v2',
    reopenable: true,
  }
  beforeEach(() => {
    api.get.mockImplementation(() => Promise.resolve({ data: { items: [withdrawn] } }))
  })
  test('is a non-modal section: Escape does not close it, its own button does', async () => {
    mountLifecycle()
    await userEvent.click(screen.getByRole('button', { name: 'Снятые предложения' }))
    expect(await screen.findByText(/Снятая · ИНН/)).toBeInTheDocument()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(document.body.style.overflow).toBe('')
    await userEvent.keyboard('{Escape}')
    expect(screen.getByRole('heading', { name: `Снятые предложения за ${date}` })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Закрыть список снятых предложений' }))
    expect(screen.queryByRole('heading', { name: `Снятые предложения за ${date}` })).not.toBeInTheDocument()
  })
  test('changing the date closes the panel and drops the loaded list', async () => {
    const view = mountLifecycle()
    await userEvent.click(screen.getByRole('button', { name: 'Снятые предложения' }))
    await screen.findByText(/Снятая · ИНН/)
    view.rerender(<Lifecycle date="2026-11-21" selected={null} onClear={vi.fn()} onUpdated={vi.fn()} />)
    expect(screen.queryByRole('heading', { name: /Снятые предложения за/ })).not.toBeInTheDocument()
    expect(screen.queryByText(/Снятая · ИНН/)).not.toBeInTheDocument()
  })
})
