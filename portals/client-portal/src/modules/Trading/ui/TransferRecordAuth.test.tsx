import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { AxiosError, AxiosHeaders } from 'axios'
import { apiClient } from '@/core/api/apiClient'
import { subscribeUnauthorized } from '@/core/auth/authRuntime'
import { TransferConfirmation } from './TransferConfirmation'
import { TransferHistory } from './TransferHistory'
const block = {
  id: 9,
  chat_id: 7,
  date: '2026-11-20',
  version: 'v1',
  stale: false,
  task_ids: [1],
  items: [{ id: 1, company: 'Компания' }],
  documents: [],
  document_candidates: [],
}
const send = {
  id: 5,
  block_id: 9,
  term_id: 1,
  document_id: null,
  actual_text: null,
  actual_time: null,
  recorded_at: 'сегодня',
  corrections: [],
}
test.each(['fact', 'correction'])(
  'real 401 for %s does not refresh or retry and preserves owner snapshot',
  async (mode) => {
    sessionStorage.clear()
    const original = apiClient.defaults.adapter
    let writes = 0
    let unauthorized = 0
    const unsubscribe = subscribeUnauthorized(() => {
      unauthorized++
    })
    apiClient.defaults.adapter = async (config) => {
      if (String(config.url).endsWith('/history'))
        return { data: { sends: [send] }, status: 200, statusText: 'OK', headers: {}, config }
      writes++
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
      if (mode === 'fact') {
        render(<TransferConfirmation owner="a:u" block={block} onDone={vi.fn()} />)
        await userEvent.click(screen.getByRole('button', { name: 'Записать факт передачи' }))
        await screen.findByText(/Результат записи неизвестен/)
        expect(sessionStorage.getItem('trading-confirm-v1:a:u:9')).not.toBeNull()
      } else {
        render(<TransferHistory owner="a:u" />)
        await userEvent.click(screen.getByRole('button', { name: 'Открыть историю' }))
        await userEvent.click(await screen.findByRole('button', { name: 'Исправить запись № 5' }))
        await userEvent.type(screen.getByLabelText('Причина исправления'), 'Ошибка')
        await userEvent.click(screen.getByRole('button', { name: 'Сохранить исправление' }))
        await screen.findByText(/Результат исправления не подтверждён/)
        expect(sessionStorage.getItem('trading-correction-v1:a:u')).not.toBeNull()
      }
      expect(writes).toBe(1)
      expect(unauthorized).toBe(1)
    } finally {
      unsubscribe()
      apiClient.defaults.adapter = original
    }
  },
)
