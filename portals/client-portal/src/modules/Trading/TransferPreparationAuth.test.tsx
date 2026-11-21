import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { AxiosError, AxiosHeaders } from 'axios'
import { apiClient } from '@/core/api/apiClient'
import { subscribeUnauthorized } from '@/core/auth/authRuntime'
import { TransferPreparation } from './TransferPreparation'
test('real apiClient 401 does not refresh or retry block creation and keeps snapshot', async () => {
  sessionStorage.clear()
  const original = apiClient.defaults.adapter
  let calls = 0
  let unauthorized = 0
  const unsubscribe = subscribeUnauthorized(() => {
    unauthorized++
  })
  apiClient.defaults.adapter = async (config) => {
    calls++
    const c = { ...config, headers: AxiosHeaders.from(config.headers) }
    throw new AxiosError('unauthorized', 'ERR_BAD_RESPONSE', c, null, {
      data: {},
      status: 401,
      statusText: 'Unauthorized',
      headers: {},
      config: c,
    })
  }
  try {
    render(
      <TransferPreparation
        owner="a:u"
        date="2026-11-20"
        chatId={7}
        tasks={[{ id: 11, term_id: 1, company: 'Компания', status: 'pending', version: 'v1' }]}
        refreshQueue={async () => true}
      />,
    )
    await userEvent.click(screen.getByRole('checkbox', { name: 'Компания' }))
    await userEvent.click(screen.getByRole('button', { name: 'Подготовить блок' }))
    expect(await screen.findByText(/Результат подготовки не подтверждён/)).toBeInTheDocument()
    expect(calls).toBe(1)
    expect(unauthorized).toBe(1)
    expect(sessionStorage.getItem('trading-prepare-v1:a:u')).toContain('v1')
  } finally {
    unsubscribe()
    apiClient.defaults.adapter = original
  }
})
