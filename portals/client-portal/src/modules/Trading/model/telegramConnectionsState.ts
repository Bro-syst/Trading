import { z } from 'zod'
const reason = z.string().max(2000)
const roleBody = z
  .object({
    source: z.boolean(),
    recipient: z.boolean(),
    source_action: z.enum(['set', 'preserve']),
    expected_revision: z.string().min(1),
    reason,
  })
  .strict()
const bindingBody = roleBody
  .extend({
    action: z.enum(['bind', 'unbind', 'set_roles']),
    binding_id: z.string().uuid(),
    internal_chat_id: z.number().int().positive().safe().nullable(),
    expected_chat_revision: z.string().min(1).nullable(),
  })
  .strict()
export const intentSchema = z.discriminatedUnion('kind', [
  z
    .object({
      kind: z.literal('roles'),
      chatId: z.number().int().positive().safe(),
      body: roleBody,
      key: z.string().uuid(),
    })
    .strict(),
  z.object({ kind: z.literal('binding'), body: bindingBody, key: z.string().uuid() }).strict(),
  z.object({ kind: z.literal('create'), name: z.string().min(1) }).strict(),
])
export type Intent = z.infer<typeof intentSchema>
const stateSchema = z
  .object({
    chatId: z.number().int().positive().safe().nullable(),
    candidateId: z.string(),
    source: z.boolean(),
    recipient: z.boolean(),
    sourceTouched: z.boolean(),
    reason: z.string(),
    name: z.string(),
    intent: intentSchema.nullable(),
  })
  .strict()
export type ConnectionsState = z.infer<typeof stateSchema>
export const connectionsKey = (owner: string) => `telegram-connections-v1:${owner}`
export function readConnectionsState(owner: string): ConnectionsState | 'damaged' | null {
  try {
    const value = sessionStorage.getItem(connectionsKey(owner))
    return value === null ? null : stateSchema.parse(JSON.parse(value))
  } catch {
    return 'damaged'
  }
}
export function writeConnectionsState(owner: string, state: ConnectionsState) {
  sessionStorage.setItem(connectionsKey(owner), JSON.stringify(state))
}
