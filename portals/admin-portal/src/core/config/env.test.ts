import { describe, expect, it } from 'vitest'
import { parseAdminEnvironment } from './env'

describe('parseAdminEnvironment', () => {
  it('returns bounded defaults and normalizes an exact origin', () => {
    expect(parseAdminEnvironment({ apiBaseUrl: 'https://admin.example.test/' }, true)).toEqual({
      apiBaseUrl: 'https://admin.example.test',
      apiTimeoutMs: 5000,
      appVersion: 'web-1.0.0',
    })
  })

  it.each([
    { apiTimeoutMs: '5000ms' },
    { apiTimeoutMs: '0x1388' },
    { apiTimeoutMs: ' 5000 ' },
    { apiTimeoutMs: '5000\n' },
    { apiTimeoutMs: [5000] },
    { apiTimeoutMs: '999' },
    { apiTimeoutMs: '120001' },
    { appVersion: 'version with spaces' },
    { appVersion: 'v1\nforged' },
    { appVersion: '\tweb-1.0.0' },
    { appVersion: 'web-1.0.0\r' },
    { apiBaseUrl: 'https://user:secret@admin.example.test' },
    { apiBaseUrl: 'https://admin.example.test/api' },
    { apiBaseUrl: 'https://admin.example.test?secret=value' },
    { apiBaseUrl: ['https://admin.example.test'] },
    { apiBaseUrl: 'https://exa\nmple.test' },
    { apiBaseUrl: 'https://admin.example.test\t' },
    { apiBaseUrl: '\rhttps://admin.example.test' },
  ])('rejects malformed or unsafe values %#', (raw) => {
    expect(() => parseAdminEnvironment(raw, false)).toThrow()
  })

  it('rejects cleartext cross-origin API configuration in production', () => {
    expect(() => parseAdminEnvironment({ apiBaseUrl: 'http://admin.example.test' }, true))
      .toThrow('must use HTTPS in production')
  })

  it('allows an empty same-origin base URL in production', () => {
    expect(parseAdminEnvironment({ apiBaseUrl: '' }, true).apiBaseUrl).toBe('')
  })
})
