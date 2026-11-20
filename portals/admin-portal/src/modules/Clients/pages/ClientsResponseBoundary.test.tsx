import { renderHook, waitFor } from '@testing-library/react'
import { QueryClientProvider } from '@tanstack/react-query'
import type { PropsWithChildren } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/core/api/apiClient', () => ({
  apiClient: {
    get: vi.fn(),
    post: vi.fn(),
  },
}))

import { apiClient } from '@/core/api/apiClient'
import { createPortalQueryClient } from '@/core/query/createPortalQueryClient'
import { useClientUsers } from '@/modules/Clients/model/useClientDetail'

const getMock = apiClient.get as unknown as ReturnType<typeof vi.fn>

function wrapper({ children }: PropsWithChildren) {
  return (
    <QueryClientProvider client={createPortalQueryClient()}>
      {children}
    </QueryClientProvider>
  )
}

describe('Clients adapter to React state boundary', () => {
  beforeEach(() => getMock.mockReset())

  it('projects malformed successful response before the Clients resource retains it', async () => {
    const sentinel = 'CLIENTS_REACT_STATE_SENTINEL_SECRET'
    getMock.mockResolvedValue({
      data: {
        items: [{
          id: '11111111-1111-4111-8111-111111111111',
          status: sentinel,
          created_at: '2026-08-28T10:00:00+00:00',
          updated_at: '2026-08-28T11:00:00+00:00',
        }],
        total: 1,
        limit: 50,
        offset: 0,
      },
      status: 200,
      headers: { 'x-request-id': 'req-client-state' },
    })

    const { result } = renderHook(() => useClientUsers(0), { wrapper })
    await waitFor(() => expect(result.current.status).toBe('error'))

    expect(result.current.error).toEqual({
      kind: 'unknown',
      status: 200,
      code: 'api_response_contract_invalid',
      requestId: 'req-client-state',
    })
    expect(Reflect.ownKeys(result.current.error as object).sort()).toEqual(['code', 'kind', 'requestId', 'status'])
    expect(JSON.stringify(result.current.error)).not.toContain(sentinel)
    expect(result.current.error).not.toHaveProperty('issues')
  })
})
