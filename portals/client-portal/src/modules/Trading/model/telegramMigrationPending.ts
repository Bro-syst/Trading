export type PendingMigration = { key: string; body: { expected_revision: string; reason: string } }
let currentOwner: string | null = null
const pending = new Map<string, PendingMigration>()
export function observeMigrationOwner(owner: string) {
  if (currentOwner !== owner) {
    pending.clear()
    currentOwner = owner
  }
}
export function clearMigrationOwner(owner: string) {
  if (currentOwner === owner) {
    pending.clear()
    currentOwner = null
  }
}
export function getMigrationPending(owner: string, chatId: string) {
  observeMigrationOwner(owner)
  return pending.get(chatId) ?? null
}
export function setMigrationPending(owner: string, chatId: string, value: PendingMigration | null) {
  if (currentOwner !== owner) return
  if (value) pending.set(chatId, value)
  else pending.delete(chatId)
}
