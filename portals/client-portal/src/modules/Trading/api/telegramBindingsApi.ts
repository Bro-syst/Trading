import { z } from 'zod'
import { apiClient } from '@/core/api/apiClient'
import { decodeApiResponse } from '@/core/api/errors'
import { camelize } from './telegramApi'
import { binding, type Candidate } from './telegramCandidatesApi'
const prefix = '/api/client/v1/trading/telegram'
const id = z.number().int().positive().safe()
const revision = z.string().min(1)
const basis = z.enum(['migration_from_offer', 'observed_offer', 'user', 'none'])
const roles = z
  .object({
    internal_chat_id: id,
    name: z.string(),
    source: z.boolean(),
    source_basis: basis,
    recipient: z.boolean(),
    revision,
  })
  .strict()
const source = roles.extend({ hidden: z.boolean() }).strict()
const sources = z.object({ items: z.array(source), next_cursor: z.string().nullable() }).strict()
export type Roles = {
  internalChatId: number
  name: string
  source: boolean
  sourceBasis: 'migration_from_offer' | 'observed_offer' | 'user' | 'none'
  recipient: boolean
  revision: string
}
export type Source = Roles & { hidden: boolean }
export async function getSources(
  q: string,
  includeHidden: boolean,
  cursor: string | null,
  signal?: AbortSignal,
): Promise<{ items: Source[]; nextCursor: string | null }> {
  const response = await apiClient.get(`${prefix}/sources`, {
    params: { q, include_hidden: includeHidden, ...(cursor === null ? {} : { cursor }) },
    signal,
  })
  return decodeApiResponse(
    response,
    (data) => camelize(sources.parse(data)) as { items: Source[]; nextCursor: string | null },
  )
}
export async function getRoles(chatId: number, signal?: AbortSignal): Promise<Roles> {
  const response = await apiClient.get(`${prefix}/internal-chats/${chatId}/roles`, { signal })
  return decodeApiResponse(response, (data) => camelize(roles.parse(data)) as Roles)
}
export type RoleChange = {
  source: boolean
  source_action: 'set' | 'preserve'
  recipient: boolean
  expected_revision: string
  reason: string
}
export async function putRoles(chatId: number, body: RoleChange, key: string): Promise<Roles> {
  const response = await apiClient.put(`${prefix}/internal-chats/${chatId}/roles`, body, {
    skipAuthRefresh: true,
    headers: { 'Idempotency-Key': key },
  })
  return decodeApiResponse(response, (data) => camelize(roles.parse(data)) as Roles)
}
export type BindingChange = {
  action: 'bind' | 'unbind' | 'set_roles'
  binding_id: string
  expected_revision: string
  internal_chat_id: number | null
  expected_chat_revision: string | null
  source: boolean
  source_action: 'set' | 'preserve'
  recipient: boolean
  reason: string
}
export async function postBinding(body: BindingChange, key: string): Promise<Candidate> {
  const response = await apiClient.post(`${prefix}/bindings`, body, {
    skipAuthRefresh: true,
    headers: { 'Idempotency-Key': key },
  })
  return decodeApiResponse(
    response,
    (data) => camelize(z.object({ binding }).strict().parse(data).binding) as Candidate,
  )
}
