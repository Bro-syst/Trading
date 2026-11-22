import { describe, expect, it, vi } from 'vitest'
import { apiClient } from '@/core/api/apiClient'
import { fetchDeals, fetchDealSource } from './dealsApi'

const empty = { items: [], total: 0, groups: { overdue: 0, today: 0, future: 0, undated: 0 }, archived_unfinished: 0 }
describe('deals API contract', () => {
  it('passes local calendar date and timezone to the server', async () => {
    const get = vi.spyOn(apiClient, 'get').mockResolvedValueOnce({ data: empty })
    const signal = new AbortController().signal
    const params = { view: 'work', local_date: '2026-11-22', time_zone: 'Europe/Podgorica', offset: 0 }
    expect(await fetchDeals(params, signal)).toEqual(empty)
    expect(get).toHaveBeenCalledWith('/api/client/v1/trading/deals', { params, signal })
    get.mockRestore()
  })
  it('rejects invalid response shapes without exposing server content', async () => {
    const get = vi.spyOn(apiClient, 'get').mockResolvedValueOnce({ data: { ...empty, unexpected: 'secret' } })
    await expect(fetchDeals({}, new AbortController().signal)).rejects.toMatchObject({
      code: 'api_response_contract_invalid',
    })
    get.mockRestore()
  })
  it('rejects an incomplete source instead of inferring unknown conditions', async () => {
    const get = vi.spyOn(apiClient, 'get').mockResolvedValueOnce({ data: { item: { term_id: 1 } } })
    await expect(fetchDealSource(1, new AbortController().signal)).rejects.toMatchObject({
      code: 'api_response_contract_invalid',
    })
    get.mockRestore()
  })
})

it('decodes full detail and rejects a mismatched deal identifier', async () => {
  const { fetchDeal } = await import('./dealsApi')
  const value = fullDeal()
  const get = vi.spyOn(apiClient, 'get').mockResolvedValue({ data: { item: value, history: [], documents: [] } })
  expect((await fetchDeal(1, new AbortController().signal)).item.amount).toBe('0')
  await expect(fetchDeal(2, new AbortController().signal)).rejects.toMatchObject({
    code: 'api_response_contract_invalid',
  })
  get.mockRestore()
})
it('sends mutation bodies without automatic auth refresh and strictly decodes the result', async () => {
  const { createDeal, editDeal, transitionDeal, uploadDealDocuments } = await import('./dealsApi')
  const post = vi.spyOn(apiClient, 'post')
  post
    .mockResolvedValueOnce({ data: { item: fullDeal(), duplicate: false } })
    .mockResolvedValueOnce({ data: { item: fullDeal() } })
    .mockResolvedValueOnce({ data: { item: fullDeal() } })
    .mockResolvedValueOnce({ data: { documents: [], version: 'v2', duplicate: false } })
  const body = { version: 'v1' }
  expect((await createDeal(body)).duplicate).toBe(false)
  expect((await editDeal(1, body)).id).toBe(1)
  expect((await transitionDeal(1, body)).id).toBe(1)
  expect((await uploadDealDocuments(1, body)).version).toBe('v2')
  for (const call of post.mock.calls) expect(call[2]).toEqual({ skipAuthRefresh: true })
  post.mockRestore()
})
function fullDeal() {
  const value = { value: null, unit: null, basis: null, text: null, provenance: null }
  const details = { subject: null, delivery: null, conditions: null, restrictions: null, vat: null }
  return {
    id: 1,
    version: 'v1',
    term_id: 3,
    offer: {
      term_id: 3,
      message_id: 5,
      offer_date: '2026-11-22',
      company_id: 2,
      company_name: 'Компания',
      inn: null,
      source_chat: { id: 7, name: 'Источник', platform: null },
      source_rate: value,
      client_rate: value,
      amount: null,
      currency: null,
      details,
      raw_details: details,
      warnings: [],
    },
    executor: { id: 4, type: 'chat', name: 'Исполнитель', platform: null },
    payer: null,
    amount: '0',
    currency: null,
    source_percent: null,
    sale_percent: null,
    comment: null,
    next_action: { text: null, due_date: null, party: null },
    status: 'created',
    archived: false,
    created_at: '2026-11-22T12:00:00Z',
    updated_at: '2026-11-22T12:00:00Z',
    paid_at: null,
    closed_at: null,
  }
}
it('reads source and catalog with abortable requests and checks the source identity', async () => {
  const { fetchDealChats, fetchDealSource, fetchDealMessage } = await import('./dealsApi')
  const signal = new AbortController().signal
  const value = fullDeal()
  const source = {
    term_id: 3,
    message_id: 5,
    version: 'v1',
    active: false,
    replaced_by: null,
    snapshot: value.offer,
    suggested_source_percent: null,
    suggested_sale_percent: null,
  }
  const get = vi
    .spyOn(apiClient, 'get')
    .mockResolvedValueOnce({ data: { item: source } })
    .mockResolvedValueOnce({ data: { item: { ...source, term_id: 7 } } })
    .mockResolvedValueOnce({
      data: { chats: [{ id: 4, name: 'Чат', platform: null, hidden: true, recipient: false }] },
    })
    .mockResolvedValueOnce({
      data: { id: 5, text: 'Исходник', date: '2026-11-22', time: null, author: null, chat: 'Чат', platform: null },
    })
  expect((await fetchDealSource(3, signal)).active).toBe(false)
  await expect(fetchDealSource(3, signal)).rejects.toMatchObject({ code: 'api_response_contract_invalid' })
  expect((await fetchDealChats(signal))[0].hidden).toBe(true)
  expect((await fetchDealMessage(5, signal)).text).toBe('Исходник')
  get.mockRestore()
})
it('downloads as a blob without retrying authentication', async () => {
  const { downloadDealDocument } = await import('./dealsApi')
  const blob = new Blob(['file'])
  const get = vi.spyOn(apiClient, 'get').mockResolvedValueOnce({ data: blob })
  expect(await downloadDealDocument(1, 2)).toBe(blob)
  expect(get).toHaveBeenCalledWith('/api/client/v1/trading/deals/1/documents/2', {
    responseType: 'blob',
    skipAuthRefresh: true,
  })
  get.mockRestore()
})
