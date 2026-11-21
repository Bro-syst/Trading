import { downloadDocument, postDocuments, postDocumentShare } from './tradingFilesApi'
import {
  fetchCompanies,
  fetchCreateChats,
  fetchSources,
  fetchWithdrawn,
  postCard,
  postCreateOffer,
  postLifecycle,
  postPublicText,
  productGroupsQuery,
  readBoth,
  searchCards,
  searchOffers,
  vatOptionsQuery,
} from './tradingApi'
import {
  fetchChatDirectory,
  fetchChats,
  fetchConfirmationBlock,
  fetchPreparationTasks,
  fetchPreparedBlock,
  fetchQueue,
  postBlock,
  postBlockSend,
  postChatOperation,
  postCorrection,
} from './tradingTransferApi'

const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('@/core/api/apiClient', () => ({ apiClient: api }))

const P = '/api/client/v1/trading'
beforeEach(() => {
  api.get.mockReset()
  api.post.mockReset()
})

// The calls must keep their exact URL, parameters and options: tests of the components and the server contract rely on them.
test('search keeps the query string of the page filters and drops empty values', async () => {
  api.get.mockResolvedValue({ data: { results: [], coverage_warning: '' } })
  const signal = new AbortController().signal
  await searchOffers({ date: '2026-11-20', q: '', offer_type: 'company' }, signal)
  expect(api.get).toHaveBeenCalledWith(`${P}/search?date=2026-11-20&offer_type=company`, { signal })
})

test('search of a day sends the date as a parameter', async () => {
  api.get.mockResolvedValue({ data: { results: [] } })
  await expect(searchCards('2026-11-20')).resolves.toEqual([])
  expect(api.get).toHaveBeenCalledWith(`${P}/search`, { params: { date: '2026-11-20' } })
})

test('a malformed answer is reported as a contract error', async () => {
  api.get.mockResolvedValue({ data: { results: 'x' } })
  await expect(searchCards('2026-11-20')).rejects.toMatchObject({ code: 'api_response_contract_invalid' })
})

test('catalog query options keep their query keys', async () => {
  expect(productGroupsQuery.queryKey).toEqual(['trading-groups'])
  expect(vatOptionsQuery.queryKey).toEqual(['trading-vat'])
  const signal = new AbortController().signal
  api.get.mockResolvedValueOnce({ data: { groups: ['a'] } }).mockResolvedValueOnce({ data: { values: ['b'] } })
  const context = { signal } as never
  await expect((productGroupsQuery.queryFn as (c: never) => Promise<string[]>)(context)).resolves.toEqual(['a'])
  await expect((vatOptionsQuery.queryFn as (c: never) => Promise<string[]>)(context)).resolves.toEqual(['b'])
  expect(api.get).toHaveBeenNthCalledWith(1, `${P}/product-groups`, { signal })
  expect(api.get).toHaveBeenNthCalledWith(2, `${P}/vat-options`, { signal })
})

test('reads without a signal keep a single argument', async () => {
  api.get.mockResolvedValue({ data: { chats: [] } })
  await fetchChatDirectory()
  expect(api.get).toHaveBeenLastCalledWith(`${P}/chat-directory`)
  api.get.mockResolvedValue({ data: { sends: [] } })
  await expect(fetchConfirmationBlock(1)).rejects.toBeTruthy()
  expect(api.get).toHaveBeenLastCalledWith(`${P}/blocks/1`)
  await expect(fetchPreparedBlock(2)).rejects.toBeTruthy()
  expect(api.get).toHaveBeenLastCalledWith(`${P}/blocks/2`)
})

test('chat operations post to the route of their kind and never refresh the session', async () => {
  api.post.mockResolvedValue({ data: {} })
  const routes = { create: 'chat', recipient: 'recipient', platform: 'chat-platform', visibility: 'chat-visibility' }
  for (const [kind, path] of Object.entries(routes)) {
    await postChatOperation(kind as keyof typeof routes, { chat_id: 1 })
    expect(api.post).toHaveBeenLastCalledWith(`${P}/${path}`, { chat_id: 1 }, { skipAuthRefresh: true })
  }
})

test('writes pass the body unchanged and skip the session refresh', async () => {
  api.post.mockResolvedValue({ data: {} })
  const body = { date: '2026-11-20' }
  for (const call of [
    () => postCard(7, body),
    () => postPublicText(7, body),
    () => postLifecycle(7, body),
    () => postDocuments(7, body),
    () => postDocumentShare(7, 3, body),
    () => postBlock(body),
    () => postBlockSend(5, body),
    () => postCorrection(body),
  ])
    await expect(call()).rejects.toMatchObject({ code: 'api_response_contract_invalid' })
  expect(api.post.mock.calls).toEqual([
    [`${P}/terms/7/card`, body, { skipAuthRefresh: true }],
    [`${P}/terms/7/public-text`, body, { skipAuthRefresh: true }],
    [`${P}/terms/7/lifecycle`, body, { skipAuthRefresh: true }],
    [`${P}/terms/7/documents`, body, { skipAuthRefresh: true }],
    [`${P}/terms/7/documents/3/share`, body, { skipAuthRefresh: true }],
    [`${P}/blocks`, body, { skipAuthRefresh: true }],
    [`${P}/blocks/5/send`, body, { skipAuthRefresh: true }],
    [`${P}/correction`, body, { skipAuthRefresh: true }],
  ])
  await expect(postCreateOffer(body)).rejects.toBeTruthy()
  expect(api.post).toHaveBeenLastCalledWith(`${P}/offers/create`, body)
})

test('document download asks for a blob and returns the raw body', async () => {
  const blob = new Blob(['x'])
  api.get.mockResolvedValue({ data: blob })
  const signal = new AbortController().signal
  await expect(downloadDocument(4, signal)).resolves.toBe(blob)
  expect(api.get).toHaveBeenCalledWith(`${P}/documents/4`, { responseType: 'blob', signal })
})

test('other reads keep their parameters', async () => {
  api.get.mockResolvedValue({ data: {} })
  const signal = new AbortController().signal
  await expect(fetchCompanies('ООО Ромашка')).rejects.toBeTruthy()
  expect(api.get).toHaveBeenLastCalledWith(
    `${P}/companies?q=%D0%9E%D0%9E%D0%9E+%D0%A0%D0%BE%D0%BC%D0%B0%D1%88%D0%BA%D0%B0`,
    {},
  )
  await expect(fetchSources('2026-11-20', signal)).rejects.toBeTruthy()
  expect(api.get).toHaveBeenLastCalledWith(`${P}/sources`, { params: { date: '2026-11-20' }, signal })
  await expect(fetchChats('2026-11-20')).rejects.toBeTruthy()
  expect(api.get).toHaveBeenLastCalledWith(`${P}/chats`, { params: { date: '2026-11-20' } })
  await expect(fetchQueue('2026-11-20', 9, signal)).rejects.toBeTruthy()
  expect(api.get).toHaveBeenLastCalledWith(`${P}/tasks`, { params: { date: '2026-11-20', chat_id: 9 }, signal })
})

test('the tasks of a chat and the withdrawn offers of a day keep their parameters', async () => {
  api.get.mockResolvedValue({ data: { tasks: [], items: [] } })
  await expect(fetchPreparationTasks('2026-11-20', 9)).resolves.toEqual([])
  expect(api.get).toHaveBeenLastCalledWith(`${P}/tasks`, { params: { date: '2026-11-20', chat_id: 9 } })
  await expect(fetchWithdrawn('2026-11-20')).resolves.toEqual([])
  expect(api.get).toHaveBeenLastCalledWith(`${P}/withdrawn`, { params: { date: '2026-11-20' } })
})

describe('answers keep their strict shape', () => {
  const contract = { code: 'api_response_contract_invalid' }
  const item = {
    term_id: 1,
    company: 'Компания',
    inn: null,
    source_chat: 'Чат',
    date: '2026-11-20',
    offer_type: 'company',
    terms: {},
    client_fields: {},
    unknown: [],
    match: 'full',
  }

  test('a send result needs at least one send id', async () => {
    api.post.mockResolvedValue({ data: { id: 4, send_ids: [], warning: null } })
    await expect(postBlockSend(4, {})).rejects.toMatchObject(contract)
    api.post.mockResolvedValue({ data: { id: 4, send_ids: [4], warning: null } })
    await expect(postBlockSend(4, {})).resolves.toEqual({ id: 4, send_ids: [4], warning: null })
  })

  test('a withdrawn offer needs a version', async () => {
    const withdrawn = { ...item, version: 'v1', reopenable: true }
    api.get.mockResolvedValue({ data: { items: [{ ...withdrawn, version: '' }] } })
    await expect(fetchWithdrawn('2026-11-20')).rejects.toMatchObject(contract)
    api.get.mockResolvedValue({ data: { items: [withdrawn] } })
    await expect(fetchWithdrawn('2026-11-20')).resolves.toHaveLength(1)
  })

  test('a creation result must say whether it is a duplicate', async () => {
    const result = { item, term_id: 1, invoice_id: null }
    api.post.mockResolvedValue({ data: result })
    await expect(postCreateOffer({})).rejects.toMatchObject(contract)
    api.post.mockResolvedValue({ data: { ...result, duplicate: false } })
    await expect(postCreateOffer({})).resolves.toMatchObject({ duplicate: false })
  })

  test('a chat of the creation window must say whether it is hidden', async () => {
    const signal = new AbortController().signal
    api.get.mockResolvedValue({ data: { chats: [{ id: 2, name: 'Чат' }] } })
    await expect(fetchCreateChats(signal)).rejects.toMatchObject(contract)
    api.get.mockResolvedValue({ data: { chats: [{ id: 2, name: 'Чат', hidden: false }] } })
    await expect(fetchCreateChats(signal)).resolves.toEqual({ chats: [{ id: 2, name: 'Чат', hidden: false }] })
  })
})

describe('readBoth', () => {
  const contract = { kind: 'unknown', code: 'api_response_contract_invalid' }
  const settled = (promise: Promise<unknown>) => {
    const state = { done: false }
    promise.then(
      () => (state.done = true),
      () => (state.done = true),
    )
    return state
  }
  const flush = () => new Promise((resolve) => setTimeout(resolve, 10))

  test('returns both answers in order', async () => {
    await expect(readBoth(Promise.resolve(1), Promise.resolve('b'))).resolves.toEqual([1, 'b'])
  })

  test('a failed request rejects at once with its own error, whichever one it is', async () => {
    const hanging = new Promise(() => undefined)
    const first = readBoth(Promise.reject({ kind: 'network' }), hanging)
    await expect(first).rejects.toEqual({ kind: 'network' })
    await expect(readBoth(hanging, Promise.reject({ status: 500 }))).rejects.toEqual({ status: 500 })
  })

  test('a contract error is held until the other request has finished, the first one wins', async () => {
    let finish!: (value: string) => void
    const slow = new Promise<string>((resolve) => (finish = resolve))
    const first = readBoth(Promise.reject(contract), slow)
    const state = settled(first)
    await flush()
    expect(state.done).toBe(false)
    finish('late')
    await expect(first).rejects.toBe(contract)
    const other = { ...contract, status: 200 }
    await expect(readBoth(Promise.resolve(1), Promise.reject(other))).rejects.toBe(other)
    await expect(readBoth(Promise.reject(contract), Promise.reject(other))).rejects.toBe(contract)
  })

  test('a failure of the other request wins over a held contract error', async () => {
    await expect(readBoth(Promise.reject(contract), Promise.reject({ kind: 'network' }))).rejects.toEqual({
      kind: 'network',
    })
  })
})
