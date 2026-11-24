import { z } from 'zod'
import type { searchOffers } from '../api/tradingApi'
import type { NotificationFile, Preview, RegisteredFile } from '../api/telegramComposeApi'
const uuid = z.string().uuid()
const id = z.number().int().positive().safe()
const upload = z.object({ kind: z.literal('upload'), key: uuid }).strict()
const registered = z
  .object({
    kind: z.literal('registered'),
    key: uuid,
    document_id: id,
    term_id: id,
    offer_date: z.string().regex(/^\d{4}-\d{2}-\d{2}$/),
    document_scope: z.enum(['offer', 'company']),
  })
  .strict()
const intent = z.discriminatedUnion('kind', [upload, registered])
const state = z
  .object({ owner: z.string().min(1), draft_id: uuid, items: z.array(intent).max(10) })
  .strict()
  .superRefine((v, ctx) => {
    if (new Set(v.items.map((i) => i.key)).size !== v.items.length) ctx.addIssue({ code: z.ZodIssueCode.custom })
  })
export type FileIntent = z.infer<typeof intent>
export type Attachment = {
  intent: FileIntent
  status:
    | 'unstarted'
    | 'preparing'
    | 'unknown'
    | 'ready'
    | 'unavailable'
    | 'rejected'
    | 'corrupt'
    | 'missing'
    | 'access_denied'
    | 'storage_error'
    | 'network_error'
    | 'check_error'
  file: NotificationFile | null
  browserFile: File | null
  errorStatus?: number
  errorCode?: string
}
export type ComposeDraft = {
  owner: string
  draftId: string
  text: string
  bindingIds: string[]
  routeIds: number[]
  mode: 'separate' | 'caption'
  captionFileId: string | null
  attachments: Attachment[]
  preview: Preview | null
  storageDamaged: boolean
  captionChosen: boolean
  routeSourceId: number | null
  searchOpen: boolean
  searchDate: string
  searchText: string
  searchCards: Awaited<ReturnType<typeof searchOffers>>['results'] | null
  selectedDocs: RegisteredFile[]
}
const prefix = 'telegram-compose-v1:'
const keyFor = (owner: string) => `${prefix}${owner}`
let active: ComposeDraft | null = null
const listeners = new Set<() => void>()
function emit() {
  listeners.forEach((listener) => listener())
}
export function subscribeCompose(listener: () => void) {
  listeners.add(listener)
  return () => listeners.delete(listener)
}
export function currentCompose() {
  return active
}
export function observeComposeOwner(owner: string) {
  if (active && active.owner !== owner) {
    active = null
    emit()
  }
  try {
    const keys = Array.from({ length: sessionStorage.length }, (_, i) => sessionStorage.key(i)).filter(
      (key): key is string => !!key && key.startsWith(prefix) && key !== keyFor(owner),
    )
    keys.forEach((key) => sessionStorage.removeItem(key))
  } catch {
    /* unavailable */
  }
}
export function activateCompose(owner: string): ComposeDraft {
  if (active?.owner === owner) return active
  observeComposeOwner(owner)
  active = null
  let saved: z.infer<typeof state> | null = null
  let storageDamaged = false
  try {
    const keys = Array.from({ length: sessionStorage.length }, (_, i) => sessionStorage.key(i)).filter(
      (key): key is string => !!key && key.startsWith(prefix) && key !== keyFor(owner),
    )
    keys.forEach((key) => sessionStorage.removeItem(key))
    const raw = sessionStorage.getItem(keyFor(owner))
    if (raw) {
      saved = state.parse(JSON.parse(raw))
      if (saved.owner !== owner) throw new Error('owner mismatch')
    }
  } catch {
    storageDamaged = true
  }
  active = {
    owner,
    draftId: saved?.draft_id ?? crypto.randomUUID(),
    text: '',
    bindingIds: [],
    routeIds: [],
    mode: 'separate',
    captionFileId: null,
    attachments: saved?.items.map((item) => ({ intent: item, status: 'unknown', file: null, browserFile: null })) ?? [],
    preview: null,
    storageDamaged,
    captionChosen: false,
    routeSourceId: null,
    searchOpen: false,
    searchDate: (() => {
      const d = new Date()
      return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
    })(),
    searchText: '',
    searchCards: null,
    selectedDocs: [],
  }
  return active
}
export function updateCompose(owner: string, patch: Partial<ComposeDraft>) {
  if (!active || active.owner !== owner) return
  active = { ...active, ...patch }
  emit()
}
export function persistIntents(owner: string, draftId: string, items: FileIntent[]) {
  const parsed = state.parse({ owner, draft_id: draftId, items })
  sessionStorage.setItem(keyFor(owner), JSON.stringify(parsed))
}
// Delete only the persisted file intentions belonging to this confirmed send.
// A missing or different draft may be the user's newer work and must not be touched.
export function clearSentDraftFileIntents(owner: string, draftId: string) {
  const raw = sessionStorage.getItem(keyFor(owner))
  if (raw) {
    const saved = state.parse(JSON.parse(raw))
    if (saved.owner !== owner) throw new Error('owner mismatch')
    if (saved.draft_id !== draftId) return
    sessionStorage.removeItem(keyFor(owner))
  } else if (active?.owner === owner && active.draftId === draftId && active.attachments.length) {
    throw new Error('file intentions unavailable')
  }
  if (active?.owner === owner && active.draftId === draftId) {
    updateCompose(owner, {
      attachments: [],
      preview: null,
      captionFileId: null,
      captionChosen: false,
      mode: 'separate',
    })
  }
}
export function clearCompose(owner: string) {
  if (active?.owner === owner) {
    active = null
    emit()
  }
  try {
    sessionStorage.removeItem(keyFor(owner))
  } catch {
    /* unavailable */
  }
}
export function registeredBody(item: Extract<FileIntent, { kind: 'registered' }>): RegisteredFile {
  return {
    document_id: item.document_id,
    term_id: item.term_id,
    offer_date: item.offer_date,
    document_scope: item.document_scope,
  }
}
