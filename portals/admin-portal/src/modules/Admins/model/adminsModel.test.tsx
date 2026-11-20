import { renderHook, waitFor } from '@testing-library/react'
import { useState, type PropsWithChildren } from 'react'
import { QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { I18nProvider } from '@/core/i18n/I18nProvider'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'
import { useAdminDetail } from '@/modules/Admins/model/useAdminDetail'
import { useAdminsList } from '@/modules/Admins/model/useAdminsList'

const listAdminsMock = vi.fn()
const getAdminMock = vi.fn()

vi.mock('@/modules/Admins/api/adminsApi', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/modules/Admins/api/adminsApi')>()
  return {
    ...actual,
    listAdmins: (...args: unknown[]) => listAdminsMock(...args),
    getAdmin: (...args: unknown[]) => getAdminMock(...args),
  }
})

function Wrapper({ children }: PropsWithChildren) {
  const [queryClient] = useState(createPortalQueryClient)
  return <QueryClientProvider client={queryClient}><I18nProvider>{children}</I18nProvider></QueryClientProvider>
}

describe('Admins resource error projection', () => {
  beforeEach(() => {
    listAdminsMock.mockReset()
    getAdminMock.mockReset()
  })

  it('stores only safe list error support state', async () => {
    listAdminsMock.mockRejectedValue({
      kind: 'server',
      code: 'validation_error',
      requestId: 'req-admin-list-safe',
      message: 'ADMINS_LIST_SENTINEL_SECRET',
    })
    const { result } = renderHook(() => useAdminsList(), { wrapper: Wrapper })

    await waitFor(() => expect(result.current.status).toBe('error'))
    expect(result.current.error).toBe('Check the entered data and try again.')
    expect(result.current.errorDetails).toEqual({
      kind: 'server',
      code: 'validation_error',
      requestId: 'req-admin-list-safe',
    })
    expect(JSON.stringify(result.current)).not.toContain('ADMINS_LIST_SENTINEL_SECRET')
  })

  it('stores only safe detail error support state', async () => {
    getAdminMock.mockRejectedValue({
      kind: 'not_found',
      status: 404,
      code: 'admin_not_found',
      requestId: 'req-admin-detail-safe',
      message: 'ADMINS_DETAIL_SENTINEL_SECRET',
    })
    const { result } = renderHook(() => useAdminDetail('admin-target'), { wrapper: Wrapper })

    await waitFor(() => expect(result.current.status).toBe('error'))
    expect(result.current.error).toBe('The administrator was not found.')
    expect(result.current.errorDetails).toEqual({
      kind: 'not_found',
      status: 404,
      code: 'admin_not_found',
      requestId: 'req-admin-detail-safe',
    })
    expect(JSON.stringify(result.current)).not.toContain('ADMINS_DETAIL_SENTINEL_SECRET')
  })
})
