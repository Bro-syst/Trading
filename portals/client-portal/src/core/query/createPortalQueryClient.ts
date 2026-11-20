import { QueryClient } from '@tanstack/react-query'

export function createPortalQueryClient() {
  return new QueryClient({
    defaultOptions: {
      queries: {
        gcTime: 5 * 60 * 1000,
        refetchOnWindowFocus: false,
        retry: false,
        staleTime: 30 * 1000,
      },
      mutations: { retry: false },
    },
  })
}
