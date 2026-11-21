// Characterization (step 0 of the Trading refactor): the public-text editor. Lost response, reload with the
// stored draft, 409 with the draft kept, and what two editors of the SAME card in one tab show each other
// (the shared-draft synchronisation that is implemented today by a window event). Everything is observed
// through the UI and sessionStorage; nothing here names the mechanism.
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { PublicTextEditor } from './ui/PublicTextEditor'

const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), identity: { userId: 'u', clientAccountId: 'a' } }))
vi.mock('@/core/api/apiClient', () => ({ apiClient: { get: api.get, post: api.post } }))
vi.mock('@/core/auth/useAuth', () => ({ useAuth: () => ({ user: api.identity }) }))

const date = '2026-11-20'
const key = `trading-public-text-v1:a:u:${date}:1`
const card = {
  term_id: 1,
  company: 'Компания',
  inn: null,
  source_chat: 'Чат',
  date,
  offer_type: 'company',
  terms: {},
  client_fields: {},
  unknown: [],
  match: 'full',
  version: 'v1',
  public_text: { revision: 5, text: 'Исходный текст', preview: 'Предпросмотр', stale: false, warnings: [] },
  client_comment: { revision: null, text: '' },
}
const fresh = {
  ...card,
  version: 'v2',
  public_text: { revision: 8, text: 'Серверный текст', preview: 'Серверный предпросмотр', stale: true, warnings: [] },
}
const lost = { kind: 'timeout' }
const deferred = () => {
  let resolve!: (value: unknown) => void
  let reject!: (error: unknown) => void
  const promise = new Promise((ok, fail) => {
    resolve = ok
    reject = fail
  })
  return { promise, resolve, reject }
}
beforeEach(() => {
  sessionStorage.clear()
  api.identity.userId = 'u'
  api.identity.clientAccountId = 'a'
  api.get.mockReset()
  api.post.mockReset()
  api.get.mockResolvedValue({ data: { results: [fresh] } })
})
const mount = (onSaved = vi.fn()) => render(<PublicTextEditor card={card} onSaved={onSaved} />)
async function typeText(text = ' дополнение') {
  await userEvent.click(screen.getByText('Редактировать текст для клиента'))
  await userEvent.type(screen.getByLabelText('Текст для клиента'), text)
}

describe('public text: lost response, reload, 409', () => {
  test('a lost response is not retried; the typed text stays stored and locked, also after reload', async () => {
    api.post.mockRejectedValue(lost)
    const view = mount()
    await typeText()
    await userEvent.click(screen.getByRole('button', { name: 'Сохранить текст' }))
    expect(await screen.findByText(/Сохранение не подтверждено/)).toBeInTheDocument()
    await act(async () => {})
    expect(api.post).toHaveBeenCalledTimes(1)
    expect(api.post.mock.calls[0][1]).toEqual({
      date,
      version: 'v1',
      revision: 5,
      text: 'Исходный текст дополнение',
    })
    expect(JSON.parse(sessionStorage.getItem(key)!)).toEqual({
      text: 'Исходный текст дополнение',
      version: 'v1',
      revision: 5,
      blocked: true,
    })
    expect(screen.getByLabelText('Текст для клиента')).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Сохранить текст' })).toBeDisabled()
    view.unmount()
    mount()
    expect(screen.getByLabelText('Текст для клиента')).toHaveValue('Исходный текст дополнение')
    expect(screen.getByLabelText('Текст для клиента')).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Сохранить текст' })).toBeDisabled()
    expect(screen.getByText(/Повторное сохранение заблокировано/)).toBeInTheDocument()
    expect(api.post).toHaveBeenCalledTimes(1)
  })

  test('a double click while the request is in flight sends one request; reload during the flight shows the locked draft', async () => {
    const pending = deferred()
    api.post.mockReturnValueOnce(pending.promise)
    const view = mount()
    await typeText()
    await userEvent.dblClick(screen.getByRole('button', { name: 'Сохранить текст' }))
    expect(api.post).toHaveBeenCalledTimes(1)
    view.unmount()
    mount()
    expect(screen.getByLabelText('Текст для клиента')).toHaveValue('Исходный текст дополнение')
    expect(screen.getByLabelText('Текст для клиента')).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Сохранить текст' })).toBeDisabled()
    await act(async () => {
      pending.resolve({
        data: {
          term_id: 1,
          version: 'v1',
          revision: 6,
          text: 'Исходный текст дополнение',
          preview: 'Новый предпросмотр',
          stale: false,
          warnings: [],
        },
      })
    })
    // The first instance was gone when the answer arrived: it does not report the save and the stored draft stays locked.
    expect(JSON.parse(sessionStorage.getItem(key)!).blocked).toBe(true)
    expect(api.post).toHaveBeenCalledTimes(1)
  })

  test('two submits in the same tick (before any re-render) send exactly one request', async () => {
    const pending = deferred()
    api.post.mockReturnValueOnce(pending.promise)
    mount()
    await typeText()
    const form = screen.getByRole('button', { name: 'Сохранить текст' }).closest('form')!
    act(() => {
      fireEvent.submit(form)
      fireEvent.submit(form)
    })
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1))
    await act(async () => {})
    expect(api.post).toHaveBeenCalledTimes(1)
    await act(async () => {
      pending.reject(lost)
    })
    expect(await screen.findByText(/Сохранение не подтверждено/)).toBeInTheDocument()
    expect(api.post).toHaveBeenCalledTimes(1)
  })

  test('409 keeps the typed text as a blocked draft across reload; the explicit comparison unlocks it with the new version', async () => {
    api.post.mockRejectedValueOnce({ status: 409 })
    const view = mount()
    await typeText()
    await userEvent.click(screen.getByRole('button', { name: 'Сохранить текст' }))
    expect(await screen.findByText(/Сохранение отклонено или данные изменились/)).toBeInTheDocument()
    expect(JSON.parse(sessionStorage.getItem(key)!)).toMatchObject({
      text: 'Исходный текст дополнение',
      version: 'v1',
      blocked: true,
    })
    view.unmount()
    const onSaved = vi.fn()
    mount(onSaved)
    expect(screen.getByLabelText('Текст для клиента')).toHaveValue('Исходный текст дополнение')
    expect(screen.getByLabelText('Текст для клиента')).toBeDisabled()
    expect(api.post).toHaveBeenCalledTimes(1)
    await userEvent.click(screen.getByRole('button', { name: 'Обновить карточку для сверки текста' }))
    expect(await screen.findByText('Серверный текст')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Сверил данные и продолжить редактирование текста' }))
    expect(screen.getByLabelText('Текст для клиента')).toBeEnabled()
    expect(screen.getByLabelText('Текст для клиента')).toHaveValue('Исходный текст дополнение')
    expect(JSON.parse(sessionStorage.getItem(key)!)).toMatchObject({ version: 'v2', revision: 8, blocked: false })
    api.post.mockResolvedValueOnce({
      data: {
        term_id: 1,
        version: 'v2',
        revision: 9,
        text: 'Исходный текст дополнение',
        preview: 'П',
        stale: false,
        warnings: [],
      },
    })
    await userEvent.click(screen.getByRole('button', { name: 'Сохранить текст' }))
    await waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1))
    expect(api.post.mock.calls[1][1]).toEqual({
      date,
      version: 'v2',
      revision: 8,
      text: 'Исходный текст дополнение',
    })
    expect(sessionStorage.getItem(key)).toBeNull()
  })
})

describe('public text: two editors of the same card in one tab', () => {
  const mountTwo = () =>
    render(
      <>
        <PublicTextEditor card={card} onSaved={vi.fn()} />
        <PublicTextEditor card={card} onSaved={vi.fn()} />
      </>,
    )
  const open = async () => {
    for (const summary of screen.getAllByText('Редактировать текст для клиента')) await userEvent.click(summary)
  }
  const areas = () => screen.getAllByLabelText('Текст для клиента')

  test('typing in one editor makes the other refuse to overwrite the changed draft until it is explicitly reloaded', async () => {
    mountTwo()
    await open()
    expect(areas()[1]).toBeEnabled()
    await userEvent.type(areas()[0], ' первый')
    expect(
      await screen.findByText(/Черновик изменился в другой карточке; ваш текущий ввод не заменял его/),
    ).toBeInTheDocument()
    expect(areas()[1]).toBeDisabled()
    expect(areas()[1]).toHaveValue('Исходный текст')
    expect(screen.getAllByRole('button', { name: 'Сохранить текст' })[1]).toBeDisabled()
    expect(areas()[0]).toBeEnabled()
    await userEvent.click(screen.getByRole('button', { name: 'Открыть текущий черновик текста' }))
    expect(areas()[1]).toHaveValue('Исходный текст первый')
    expect(areas()[1]).toBeEnabled()
    expect(screen.queryByRole('button', { name: 'Открыть текущий черновик текста' })).not.toBeInTheDocument()
  })

  test('while one editor saves the other cannot reload the draft; when the answer arrives it can again', async () => {
    const pending = deferred()
    api.post.mockReturnValueOnce(pending.promise)
    mountTwo()
    await open()
    await userEvent.click(screen.getAllByRole('button', { name: 'Сохранить текст' })[0])
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1))
    const reload = await screen.findByRole('button', { name: 'Открыть текущий черновик текста' })
    expect(reload).toBeDisabled()
    await act(async () => {
      pending.reject(lost)
    })
    await waitFor(() => expect(screen.getByRole('button', { name: 'Открыть текущий черновик текста' })).toBeEnabled())
    await userEvent.click(screen.getByRole('button', { name: 'Открыть текущий черновик текста' }))
    expect(screen.getAllByText(/Повторное сохранение заблокировано/).length).toBeGreaterThan(0)
    expect(areas()[1]).toBeDisabled()
    expect(api.post).toHaveBeenCalledTimes(1)
  })
})
