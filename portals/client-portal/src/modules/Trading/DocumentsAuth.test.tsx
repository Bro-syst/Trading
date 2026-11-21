import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { AxiosError, AxiosHeaders } from 'axios'
import { apiClient } from '@/core/api/apiClient'
import { Documents } from './Documents'
const file = { id: 1, name: 'Файл.pdf', intact: true, status: 'unverified', classification: 'company' }
test('private blob download refreshes authentication after 401 and retries as GET', async () => {
  const old = apiClient.defaults.adapter
  const calls: string[] = []
  const blob = new Blob([new Uint8Array([0, 255])])
  URL.createObjectURL = vi.fn(() => 'blob:test')
  URL.revokeObjectURL = vi.fn()
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  apiClient.defaults.adapter = async (config) => {
    calls.push(String(config.url))
    const c = { ...config, headers: AxiosHeaders.from(config.headers) }
    if (calls.length === 1)
      throw new AxiosError('unauthorized', 'ERR_BAD_RESPONSE', c, null, {
        data: {},
        status: 401,
        statusText: 'Unauthorized',
        headers: {},
        config: c,
      })
    return {
      data: String(config.url).includes('/auth/refresh') ? {} : blob,
      status: 200,
      statusText: 'OK',
      headers: {},
      config: c,
    }
  }
  try {
    render(<Documents documents={[file]} companyDocuments={[]} />)
    await userEvent.click(screen.getByRole('button', { name: 'Скачать Файл.pdf' }))
    await waitFor(() => expect(click).toHaveBeenCalled())
    expect(calls).toEqual([
      '/api/client/v1/trading/documents/1',
      '/api/client/v1/auth/refresh',
      '/api/client/v1/trading/documents/1',
    ])
    expect(URL.createObjectURL).toHaveBeenCalledWith(blob)
  } finally {
    apiClient.defaults.adapter = old
    click.mockRestore()
  }
})
