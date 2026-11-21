import { describe, expect, it } from 'vitest'
import { parseClientEnvironment } from './env'

describe('parseClientEnvironment', () => {
  it('returns bounded defaults and normalizes an exact origin', () => {
    expect(parseClientEnvironment({ apiBaseUrl: 'https://client.example.test/' }, true)).toEqual({
      apiBaseUrl: 'https://client.example.test',
      apiTimeoutMs: 15000,
      appVersion: 'client-web-1.0.0',
    })
  })

  it.each([
    { apiTimeoutMs: '15000ms' },
    { apiTimeoutMs: '0x3a98' },
    { apiTimeoutMs: ' 15000 ' },
    { apiTimeoutMs: '15000\n' },
    { apiTimeoutMs: [15000] },
    { apiTimeoutMs: '999' },
    { apiTimeoutMs: '120001' },
    { appVersion: 'version with spaces' },
    { appVersion: 'v1\nforged' },
    { appVersion: '\tclient-web-1.0.0' },
    { appVersion: 'client-web-1.0.0\r' },
    { apiBaseUrl: 'https://user:secret@client.example.test' },
    { apiBaseUrl: 'https://client.example.test/api' },
    { apiBaseUrl: 'https://client.example.test#fragment' },
    { apiBaseUrl: ['https://client.example.test'] },
    { apiBaseUrl: 'https://cli\nent.example.test' },
    { apiBaseUrl: 'https://client.example.test\t' },
    { apiBaseUrl: '\rhttps://client.example.test' },
  ])('rejects malformed or unsafe values %#', (raw) => {
    expect(() => parseClientEnvironment(raw, false)).toThrow()
  })

  it('rejects cleartext cross-origin API configuration in production', () => {
    expect(() => parseClientEnvironment({ apiBaseUrl: 'http://client.example.test' }, true)).toThrow(
      'must use HTTPS in production',
    )
  })

  it('allows an empty same-origin base URL in production', () => {
    expect(parseClientEnvironment({ apiBaseUrl: '' }, true).apiBaseUrl).toBe('')
  })
})
