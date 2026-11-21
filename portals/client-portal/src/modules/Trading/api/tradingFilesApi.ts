// HTTP calls of the Trading module that carry documents.
import { z } from 'zod'
import { apiClient } from '@/core/api/apiClient'
import { decodeApiResponse } from '@/core/api/errors'
import { TRADING_PREFIX } from './tradingApi'

const uploadResultSchema = z.object({
  version: z.string().min(1),
  documents: z.array(z.object({ document_id: z.number().int().positive(), status: z.literal('unverified') })),
})
export async function postDocuments(termId: number, body: unknown) {
  const response = await apiClient.post(`${TRADING_PREFIX}/terms/${termId}/documents`, body, {
    skipAuthRefresh: true,
  })
  return decodeApiResponse(response, (data) => uploadResultSchema.parse(data))
}

const shareResultSchema = z.object({
  term_id: z.number().int().positive(),
  document_id: z.number().int().positive(),
  selected: z.boolean(),
  url: z.string().nullable(),
})
export async function postDocumentShare(termId: number, documentId: number, body: unknown) {
  const response = await apiClient.post(`${TRADING_PREFIX}/terms/${termId}/documents/${documentId}/share`, body, {
    skipAuthRefresh: true,
  })
  return decodeApiResponse(response, (data) => shareResultSchema.parse(data))
}

// Returns the raw body: the caller checks that it is a Blob after its own abort check.
export async function downloadDocument(id: number, signal: AbortSignal) {
  const response = await apiClient.get(`${TRADING_PREFIX}/documents/${id}`, { responseType: 'blob', signal })
  return response.data as unknown
}
