import { useCallback, useRef, useState } from 'react'
import { addClientUser } from '@/modules/Clients/api/clientsApi'
import {
  isAmbiguousClientTransportError,
  toSafeClientError,
} from '@/modules/Clients/model/errors'

function createIdempotencyKey() {
  if (typeof crypto === 'undefined' || typeof crypto.randomUUID !== 'function') {
    throw new Error('Secure UUID generation is unavailable.')
  }
  return crypto.randomUUID()
}

function useSingleSubmission<TInput, TResult>(submit: (input: TInput, key: string) => Promise<TResult>) {
  const [isSubmitting, setIsSubmitting] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const inFlight = useRef(false)

  const run = useCallback(
    async (input: TInput) => {
      if (inFlight.current) return null
      inFlight.current = true
      setIsSubmitting(true)
      setError(null)

      try {
        const key = createIdempotencyKey()
        try {
          return await submit(input, key)
        } catch (firstError) {
          if (!isAmbiguousClientTransportError(firstError)) throw firstError
          return await submit(input, key)
        }
      } catch (nextError) {
        setError(toSafeClientError(nextError))
        return null
      } finally {
        inFlight.current = false
        setIsSubmitting(false)
      }
    },
    [submit],
  )

  const clearError = useCallback(() => setError(null), [])
  return { run, isSubmitting, error, clearError }
}

export function useAddClientUser() {
  return useSingleSubmission(addClientUser)
}
