import { CLIENT_PAGE_SIZE } from '@/modules/Clients/model/types'

export function normalizeClientOffset(value: string | null) {
  if (value === null || !/^\d+$/.test(value)) return 0
  const parsed = Number(value)
  if (!Number.isSafeInteger(parsed) || parsed < 0 || parsed % CLIENT_PAGE_SIZE !== 0) return 0
  return parsed
}

export function getLastClientPageOffset(total: number) {
  if (!Number.isSafeInteger(total) || total <= 0) return 0
  return Math.floor((total - 1) / CLIENT_PAGE_SIZE) * CLIENT_PAGE_SIZE
}

export function getClientPageRange(offset: number, itemCount: number, total: number) {
  if (itemCount <= 0 || total <= 0) return { first: 0, last: 0 }
  return {
    first: offset + 1,
    last: Math.min(offset + itemCount, total),
  }
}

export function hasNextClientPage(offset: number, itemCount: number, total: number) {
  return offset + itemCount < total
}
