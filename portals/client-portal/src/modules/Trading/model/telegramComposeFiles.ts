import { projectApiError } from '@/core/api/errors'
import { copyMessageFile, getMessageFile, getMessageFileByKey, uploadMessageFile } from '../api/telegramComposeApi'
import {
  currentCompose,
  persistIntents,
  registeredBody,
  updateCompose,
  type Attachment,
  type ComposeDraft,
  type FileIntent,
} from './telegramComposeState'
const maxFile = 10 * 1024 * 1024
const maxTotal = 20 * 1024 * 1024
const maxBody = 14 * 1024 * 1024
function draftFor(owner: string): ComposeDraft | null {
  const draft = currentCompose()
  return draft?.owner === owner ? draft : null
}
function apply(owner: string, key: string, patch: Partial<Attachment>) {
  const draft = draftFor(owner)
  if (!draft || !draft.attachments.some((item) => item.intent.key === key)) return
  updateCompose(owner, {
    attachments: draft.attachments.map((item) => (item.intent.key === key ? { ...item, ...patch } : item)),
    preview: null,
  })
}
function commit(owner: string, attachments: Attachment[]) {
  const draft = draftFor(owner)
  if (!draft || draft.storageDamaged) return false
  try {
    persistIntents(
      owner,
      draft.draftId,
      attachments.map((item) => item.intent),
    )
  } catch {
    updateCompose(owner, { storageDamaged: true })
    return false
  }
  updateCompose(owner, { attachments, preview: null })
  return true
}
function base64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onerror = () => reject(new Error('File read failed'))
    reader.onload = () => {
      if (!(reader.result instanceof ArrayBuffer)) {
        reject(new Error('File read failed'))
        return
      }
      const bytes = new Uint8Array(reader.result)
      let raw = ''
      for (let offset = 0; offset < bytes.length; offset += 8192)
        raw += String.fromCharCode(...bytes.subarray(offset, offset + 8192))
      resolve(btoa(raw))
    }
    reader.readAsArrayBuffer(file)
  })
}
function attachmentSize(item: Attachment) {
  return item.file?.sizeBytes ?? item.browserFile?.size ?? null
}
export async function addUploads(owner: string, files: File[]) {
  const draft = draftFor(owner)
  if (!draft || files.length === 0 || draft.storageDamaged) return false
  const sizes = draft.attachments.map(attachmentSize)
  if (
    sizes.some((size) => size === null) ||
    files.length + draft.attachments.length > 10 ||
    files.some(
      (file) =>
        file.size > maxFile ||
        !file.name ||
        [...file.name].length > 255 ||
        Array.from(file.name).some(
          (ch) => ch === '/' || ch === '\\' || ch.charCodeAt(0) < 32 || ch.charCodeAt(0) === 127,
        ) ||
        file.type.length > 255 ||
        /[^\x20-\x7e]/.test(file.type),
    ) ||
    sizes.reduce<number>((sum, size) => sum + (size ?? 0), 0) + files.reduce((sum, file) => sum + file.size, 0) >
      maxTotal
  )
    return false
  const added: Attachment[] = files.map((file) => ({
    intent: { kind: 'upload', key: crypto.randomUUID() },
    status: 'unstarted',
    file: null,
    browserFile: file,
  }))
  if (!commit(owner, [...draft.attachments, ...added])) return false
  for (const item of added) {
    if (!(await prepare(owner, item.intent.key))) break
  }
  return true
}
export async function addRegistered(
  owner: string,
  selected: Omit<Extract<FileIntent, { kind: 'registered' }>, 'kind' | 'key'>[],
) {
  const draft = draftFor(owner)
  if (
    !draft ||
    !selected.length ||
    draft.storageDamaged ||
    draft.attachments.length + selected.length > 10 ||
    draft.attachments.some((item) => attachmentSize(item) === null)
  )
    return false
  const added: Attachment[] = selected.map((body) => ({
    intent: { kind: 'registered', key: crypto.randomUUID(), ...body },
    status: 'unstarted',
    file: null,
    browserFile: null,
  }))
  if (!commit(owner, [...draft.attachments, ...added])) return false
  for (const item of added) {
    if (!(await prepare(owner, item.intent.key))) break
  }
  return true
}
export async function prepare(owner: string, key: string) {
  const draft = draftFor(owner)
  const item = draft?.attachments.find((row) => row.intent.key === key)
  if (!draft || !item || item.status === 'preparing' || draft.storageDamaged) return false
  if (item.intent.kind === 'upload' && !item.browserFile) {
    apply(owner, key, { status: 'unknown' })
    return false
  }
  apply(owner, key, { status: 'preparing' })
  try {
    let result
    if (item.intent.kind === 'registered') result = await copyMessageFile(registeredBody(item.intent), key)
    else {
      const file = item.browserFile!
      const payload = { name: file.name, mime_type: file.type || null, content_base64: await base64(file) }
      if (new TextEncoder().encode(JSON.stringify(payload)).length > maxBody) {
        apply(owner, key, {
          status: item.status === 'unstarted' ? 'rejected' : 'unknown',
          errorStatus: 413,
          errorCode: 'request_too_large',
        })
        return false
      }
      if (!draftFor(owner)?.attachments.some((row) => row.intent.key === key)) return false
      result = await uploadMessageFile(payload, key)
    }
    apply(owner, key, {
      file: result,
      status: result.state === 'available' ? 'ready' : result.state,
      browserFile: null,
      errorStatus: undefined,
      errorCode: undefined,
    })
    return result.state === 'available'
  } catch (cause) {
    const error = projectApiError(cause)
    apply(owner, key, {
      status: error.status === 413 && item.status === 'unstarted' ? 'rejected' : 'unknown',
      errorStatus: error.status,
      errorCode: error.code,
    })
    return false
  }
}
export async function recoverFiles(owner: string) {
  const draft = draftFor(owner)
  if (!draft) return
  await Promise.all(
    draft.attachments
      .filter(
        (item) =>
          !item.file && (item.status === 'unknown' || item.status === 'unstarted' || item.status === 'preparing'),
      )
      .map(async (item) => {
        try {
          const file = await getMessageFileByKey(item.intent.key)
          apply(owner, item.intent.key, {
            file,
            status: file.state === 'available' ? 'ready' : file.state,
            browserFile: null,
            errorStatus: undefined,
            errorCode: undefined,
          })
        } catch {
          apply(owner, item.intent.key, { status: 'unknown' })
        }
      }),
  )
}
export async function verifyFiles(owner: string) {
  const draft = draftFor(owner)
  if (!draft) return
  await Promise.all(
    draft.attachments
      .filter((item) => item.file)
      .map(async (item) => {
        try {
          const file = await getMessageFile(item.file!.fileId)
          apply(owner, item.intent.key, {
            file,
            status: file.state === 'available' ? 'ready' : file.state,
            errorStatus: undefined,
            errorCode: undefined,
          })
        } catch (cause) {
          const error = projectApiError(cause)
          const status =
            error.status === 404
              ? 'missing'
              : error.status === 403
                ? 'access_denied'
                : error.status === 503
                  ? 'storage_error'
                  : error.kind === 'network' || error.kind === 'timeout'
                    ? 'network_error'
                    : 'check_error'
          apply(owner, item.intent.key, { status, errorStatus: error.status, errorCode: error.code })
        }
      }),
  )
}
export function removeAttachment(owner: string, key: string) {
  const draft = draftFor(owner)
  if (!draft) return false
  const removed = draft.attachments.find((item) => item.intent.key === key)
  if (
    !commit(
      owner,
      draft.attachments.filter((item) => item.intent.key !== key),
    )
  )
    return false
  if (removed?.file?.fileId === draft.captionFileId) updateCompose(owner, { captionFileId: null, captionChosen: true })
  return true
}
export function moveAttachment(owner: string, index: number, delta: -1 | 1) {
  const draft = draftFor(owner)
  if (!draft || index + delta < 0 || index + delta >= draft.attachments.length) return false
  const next = [...draft.attachments]
  ;[next[index], next[index + delta]] = [next[index + delta], next[index]]
  return commit(owner, next)
}
