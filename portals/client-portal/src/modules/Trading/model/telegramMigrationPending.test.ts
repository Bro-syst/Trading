import {
  clearMigrationOwner,
  getMigrationPending,
  observeMigrationOwner,
  setMigrationPending,
} from './telegramMigrationPending'
const intent = { key: 'key', body: { expected_revision: 'revision', reason: 'private evidence' } }
afterEach(() => {
  clearMigrationOwner('a:u')
  clearMigrationOwner('b:u')
})
test('keeps unresolved action only in memory for the same employee and address', () => {
  observeMigrationOwner('a:u')
  setMigrationPending('a:u', '-1', intent)
  expect(getMigrationPending('a:u', '-1')).toEqual(intent)
  expect(getMigrationPending('a:u', '-2')).toBeNull()
  expect(JSON.stringify(sessionStorage)).not.toContain('private evidence')
  setMigrationPending('a:u', '-1', null)
  expect(getMigrationPending('a:u', '-1')).toBeNull()
})
test('employee change or logout clears pending and old in-flight work cannot restore it', () => {
  observeMigrationOwner('a:u')
  setMigrationPending('a:u', '-1', intent)
  observeMigrationOwner('b:u')
  setMigrationPending('a:u', '-1', intent)
  expect(getMigrationPending('b:u', '-1')).toBeNull()
  setMigrationPending('b:u', '-1', intent)
  clearMigrationOwner('b:u')
  setMigrationPending('b:u', '-1', intent)
  expect(getMigrationPending('b:u', '-1')).toBeNull()
})
