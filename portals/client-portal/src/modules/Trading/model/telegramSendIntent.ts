import { z } from 'zod'
const prefix = 'telegram-send-v1:'
const listeners = new Set<() => void>()
const emit = () => listeners.forEach((listener) => listener())
export function subscribeSendIntents(listener: () => void) {
  listeners.add(listener)
  return () => listeners.delete(listener)
}
export function isDraftSendPending(owner: string, draftId: string) {
  try {
    return readSendIntents(owner).some((item) => item.draft_id === draftId)
  } catch {
    return true
  }
}
const uuid = z.string().uuid()
const intentSchema = z
  .object({
    owner: z.string().min(1),
    draft_id: uuid,
    key: uuid,
    preview_id: uuid,
    expected_revision: z.string().min(1),
    created_at: z.string().datetime({ offset: true }),
  })
  .strict()
const storedSchema = z
  .array(intentSchema)
  .max(100)
  .superRefine((items, ctx) => {
    if (
      new Set(items.map((item) => item.key)).size !== items.length ||
      new Set(items.map((item) => item.draft_id)).size !== items.length
    )
      ctx.addIssue({ code: z.ZodIssueCode.custom })
  })
export type SendIntent = z.infer<typeof intentSchema>
export function readSendIntents(owner: string): SendIntent[] {
  const raw = sessionStorage.getItem(prefix + owner)
  if (!raw) return []
  const items = storedSchema.parse(JSON.parse(raw))
  if (items.some((item) => item.owner !== owner)) throw new Error('Owner mismatch')
  return items
}
export function saveSendIntent(intent: SendIntent) {
  const item = intentSchema.parse(intent)
  const previous = readSendIntents(item.owner)
  if (previous.some((row) => row.draft_id === item.draft_id)) throw new Error('Draft has an unresolved send')
  sessionStorage.setItem(prefix + item.owner, JSON.stringify(storedSchema.parse([...previous, item])))
  emit()
}
export function clearSendIntent(owner: string, draftId: string, key: string) {
  const remaining = readSendIntents(owner).filter((item) => item.draft_id !== draftId || item.key !== key)
  if (remaining.length) sessionStorage.setItem(prefix + owner, JSON.stringify(remaining))
  else sessionStorage.removeItem(prefix + owner)
  emit()
}
export function clearSendOwner(owner: string) {
  try {
    sessionStorage.removeItem(prefix + owner)
    emit()
  } catch {
    /* unavailable */
  }
}
export function observeSendOwner(owner: string) {
  try {
    const keys = Array.from({ length: sessionStorage.length }, (_, i) => sessionStorage.key(i)).filter(
      (key): key is string => !!key && key.startsWith(prefix) && key !== prefix + owner,
    )
    keys.forEach((key) => sessionStorage.removeItem(key))
    if (keys.length) emit()
  } catch {
    /* unavailable */
  }
}
