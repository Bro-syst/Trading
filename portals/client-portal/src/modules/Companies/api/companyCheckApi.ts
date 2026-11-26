import { z } from 'zod'
import { apiClient } from '@/core/api/apiClient'
import { decodeApiResponse } from '@/core/api/errors'
import type { CompanyQuery } from '../model/companyCard'

const prefix = '/api/client/v1/trading'
const record = z.record(z.unknown())
const candidate = z
  .object({
    name: z.string().nullable(),
    inn: z.string().nullable(),
    kpp: z.string().nullable(),
    ogrn: z.string().nullable(),
    data: record,
    provider_fields: record,
  })
  .strict()
const reply = z
  .object({
    schema_version: z.literal(3),
    query: z.object({ kind: z.enum(['inn', 'ogrn']), value: z.string() }).strict(),
    state: z.enum(['ok', 'not_found', 'unavailable', 'error']),
    checked_at: z.string(),
    error_code: z.string().nullable(),
    possibly_truncated: z.boolean(),
    candidates: z.array(candidate),
  })
  .strict()
export type CompanyCandidate = z.infer<typeof candidate>
export type CompanyCheckReply = z.infer<typeof reply>

/** Справочная проверка: сервер обращается к DaData и ничего не сохраняет. */
export async function checkCompany(query: CompanyQuery, signal?: AbortSignal) {
  const response = await apiClient.post(`${prefix}/company-check`, { query: query.value }, { signal })
  return decodeApiResponse(response, (data) => reply.parse(data))
}

/** Что показать, когда DaData не дала карточку. */
export function problemText(result: CompanyCheckReply): string | null {
  if (result.state === 'ok') return null
  if (result.state === 'not_found') return 'По этому номеру DaData ничего не нашла. Проверьте цифры.'
  const reasons: Record<string, string> = {
    authentication: 'Не настроен ключ DaData на сервере или он не принят. Проверьте DADATA_API_KEY.',
    forbidden: 'DaData отказала в доступе: проверьте тариф и лимиты ключа.',
    rate_limited: 'DaData ограничила число запросов. Повторите проверку чуть позже.',
    timeout: 'DaData не ответила вовремя. Повторите проверку.',
    network: 'Нет связи с DaData. Повторите проверку.',
    upstream: 'DaData вернула ошибку. Повторите проверку позже.',
    result_too_large: 'Ответ DaData слишком большой, чтобы показать его целиком.',
    invalid_response: 'DaData вернула ответ в неожиданном виде.',
  }
  return reasons[result.error_code ?? ''] ?? 'DaData сейчас недоступна. Повторите проверку позже.'
}
