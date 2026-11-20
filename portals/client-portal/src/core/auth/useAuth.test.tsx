import { renderHook } from '@testing-library/react'
import { useAuth } from './useAuth'

test('fails explicitly outside AuthProvider', () => {
  const consoleError = vi.spyOn(console, 'error').mockImplementation(() => undefined)
  expect(() => renderHook(() => useAuth())).toThrow('useAuth must be used inside AuthProvider')
  consoleError.mockRestore()
})
