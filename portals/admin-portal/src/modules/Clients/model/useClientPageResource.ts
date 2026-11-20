import { useQuery } from '@tanstack/react-query'
import { projectApiError, type ApiError } from '@/core/api/errors/ApiError'
import { CLIENT_PAGE_SIZE, type Page } from '@/modules/Clients/model/types'

export type ClientPageRequestIdentity = {
  collectionKey: string
  requestedOffset: number
  generation: number
}

export type ClientPageReady<T> = {
  identity: ClientPageRequestIdentity
  page: Page<T>
}

const pageProtocolError: ApiError = {
  kind: 'unknown',
  code: 'client_page_protocol_mismatch',
}

export function useClientPageResource<T>({
  collectionKey,
  requestedOffset,
  load,
}: {
  collectionKey: string
  requestedOffset: number
  load: (offset: number, signal?: AbortSignal) => Promise<Page<T>>
}) {
  const query = useQuery({
    queryKey: ['clients', collectionKey, requestedOffset],
    staleTime: 0,
    queryFn: async ({ signal }) => {
      try {
        const page = await load(requestedOffset, signal)
        if (page.offset !== requestedOffset || page.limit !== CLIENT_PAGE_SIZE) {
          throw pageProtocolError
        }
        return page
      } catch (error) {
        throw projectApiError(error)
      }
    },
  })
  const safeError = query.error ? projectApiError(query.error) : null
  const identity: ClientPageRequestIdentity = {
    collectionKey,
    requestedOffset,
    generation: query.dataUpdatedAt,
  }
  const readyPage: ClientPageReady<T> | null = query.data
    ? { identity, page: query.data }
    : null

  return {
    status: query.isPending || query.isFetching
      ? 'loading' as const
      : query.isError
        ? 'error' as const
        : 'ready' as const,
    page: readyPage?.page ?? null,
    readyPage,
    error: safeError,
    reload: async () => { await query.refetch() },
    reloadOrThrow: async () => {
      const result = await query.refetch({ throwOnError: true })
      if (result.error) throw projectApiError(result.error)
    },
  }
}
