import { z } from 'zod'
import { apiClient } from '@/core/api/apiClient'
import { decodeApiResponse } from '@/core/api/errors'
import { camelize } from './telegramApi'
const id = z.number().int().positive().safe()
const ids = z
  .array(id)
  .max(1000)
  .refine((items) => new Set(items).size === items.length)
const route = z.object({ source_id: id, recipient_ids: ids, revision: z.string().min(1) }).strict()
export type Route = { sourceId: number; recipientIds: number[]; revision: string }
const prefix = '/api/client/v1/trading/telegram/routes'
function decode(response: { data: unknown }, sourceId: number, expectedIds?: number[]): Route {
  return decodeApiResponse(response, (data) => {
    const parsed = route.parse(data)
    if (parsed.source_id !== sourceId) throw new Error('Unexpected source')
    if (
      expectedIds &&
      (parsed.recipient_ids.length !== expectedIds.length ||
        parsed.recipient_ids.some((id) => !expectedIds.includes(id)))
    )
      throw new Error('Unexpected recipients')
    return camelize(parsed) as Route
  })
}
export async function getRoute(sourceId: number, signal?: AbortSignal): Promise<Route> {
  return decode(await apiClient.get(`${prefix}/${sourceId}`, { signal }), sourceId)
}
export async function putRoute(
  sourceId: number,
  recipientIds: number[],
  expectedRevision: string,
  key: string,
): Promise<Route> {
  return decode(
    await apiClient.put(
      `${prefix}/${sourceId}`,
      { recipient_ids: recipientIds, expected_revision: expectedRevision },
      { skipAuthRefresh: true, headers: { 'Idempotency-Key': key } },
    ),
    sourceId,
    recipientIds,
  )
}
