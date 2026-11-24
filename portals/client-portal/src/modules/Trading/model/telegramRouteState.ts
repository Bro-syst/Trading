import { z } from 'zod'
const id = z.number().int().positive().safe()
const ids = z
  .array(id)
  .max(1000)
  .refine((items) => new Set(items).size === items.length)
const pending = z.object({ recipientIds: ids, expectedRevision: z.string().min(1), key: z.string().uuid() }).strict()
const state = z.object({ recipientIds: ids, pending: pending.nullable() }).strict()
export type RouteDraft = z.infer<typeof state>
export const routeOwnerPrefix = (owner: string) => `telegram-route-v1:${owner}:`
export const routeKey = (owner: string, sourceId: number) => `${routeOwnerPrefix(owner)}${sourceId}`
export function readRouteDraft(owner: string, sourceId: number): RouteDraft | 'damaged' | null {
  try {
    const raw = sessionStorage.getItem(routeKey(owner, sourceId))
    return raw === null ? null : state.parse(JSON.parse(raw))
  } catch {
    return 'damaged'
  }
}
export function writeRouteDraft(owner: string, sourceId: number, draft: RouteDraft) {
  sessionStorage.setItem(routeKey(owner, sourceId), JSON.stringify(draft))
}
