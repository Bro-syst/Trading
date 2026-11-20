import { useCallback, useRef, useState } from 'react'
import { toSafeClientError } from '@/modules/Clients/model/errors'

export function useClientCommands(reload: () => Promise<unknown>) {
  const [pendingKey, setPendingKey] = useState<string | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [syncError, setSyncError] = useState<unknown>(null)
  const [isReloading, setIsReloading] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)
  const inFlight = useRef(false)

  const run = useCallback(
    async (key: string, command: () => Promise<unknown>, successMessage: string) => {
      if (inFlight.current) return false
      inFlight.current = true
      setPendingKey(key)
      setError(null)
      setSyncError(null)
      setNotice(null)

      try {
        try {
          await command()
        } catch (nextError) {
          setError(toSafeClientError(nextError))
          return false
        }

        setNotice(successMessage)
        try {
          await reload()
        } catch (nextError) {
          setSyncError(toSafeClientError(nextError))
        }
        return true
      } finally {
        inFlight.current = false
        setPendingKey(null)
      }
    },
    [reload],
  )

  const retryReload = useCallback(async () => {
    if (inFlight.current) return false
    inFlight.current = true
    setIsReloading(true)
    try {
      await reload()
      setSyncError(null)
      return true
    } catch (nextError) {
      setSyncError(toSafeClientError(nextError))
      return false
    } finally {
      inFlight.current = false
      setIsReloading(false)
    }
  }, [reload])

  const clearFeedback = useCallback(() => {
    setError(null)
    setSyncError(null)
    setNotice(null)
  }, [])

  return {
    pendingKey,
    error,
    syncError,
    isReloading,
    notice,
    run,
    retryReload,
    clearFeedback,
  }
}
