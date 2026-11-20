import { useCallback, useEffect, useRef } from 'react'
import type { NavigationType } from 'react-router-dom'
import { getLastClientPageOffset } from '@/modules/Clients/model/pagination'
import { CLIENT_PAGE_SIZE } from '@/modules/Clients/model/types'
import type { ClientPageReady } from '@/modules/Clients/model/useClientPageResource'

type CorrectionState = {
  episodeId: number
  collectionKey: string
  requestedOffset: number
  observedLocationKey: string
  observedNavigationType: NavigationType
  expectedAutomaticTarget: number | null
  expectedDeliberateTarget: number | null
  automaticCorrectionUsed: boolean
}

function newEpisode(
  previousId: number,
  collectionKey: string,
  requestedOffset: number,
  locationKey: string,
  navigationType: NavigationType,
  expectedDeliberateTarget: number | null = null,
): CorrectionState {
  return {
    episodeId: previousId + 1,
    collectionKey,
    requestedOffset,
    observedLocationKey: locationKey,
    observedNavigationType: navigationType,
    expectedAutomaticTarget: null,
    expectedDeliberateTarget,
    automaticCorrectionUsed: false,
  }
}

export function useOneShotPageCorrection<T>({
  collectionKey,
  requestedOffset,
  locationKey,
  navigationType,
  readyPage,
  onCorrect,
}: {
  collectionKey: string
  requestedOffset: number
  locationKey: string
  navigationType: NavigationType
  readyPage: ClientPageReady<T> | null
  onCorrect: (targetOffset: number) => void
}) {
  const stateRef = useRef<CorrectionState>(
    newEpisode(0, collectionKey, requestedOffset, locationKey, navigationType),
  )

  useEffect(() => {
    let state = stateRef.current
    const scopeChanged = state.collectionKey !== collectionKey
    const locationChanged = state.observedLocationKey !== locationKey
    const offsetChanged = state.requestedOffset !== requestedOffset

    if (scopeChanged) {
      state = newEpisode(
        state.episodeId,
        collectionKey,
        requestedOffset,
        locationKey,
        navigationType,
      )
      stateRef.current = state
    } else if (locationChanged || offsetChanged) {
      const acknowledgesAutomatic = state.expectedAutomaticTarget === requestedOffset
      const acknowledgesDeliberate = state.expectedDeliberateTarget === requestedOffset
      if (acknowledgesAutomatic || acknowledgesDeliberate) {
        state.observedLocationKey = locationKey
        state.observedNavigationType = navigationType
        state.requestedOffset = requestedOffset
        state.expectedAutomaticTarget = null
        state.expectedDeliberateTarget = null
      } else {
        state = newEpisode(
          state.episodeId,
          collectionKey,
          requestedOffset,
          locationKey,
          navigationType,
        )
        stateRef.current = state
      }
    }

    if (!readyPage || state.automaticCorrectionUsed) return
    const { identity, page } = readyPage
    const causallyCurrent = identity.collectionKey === collectionKey &&
      identity.requestedOffset === requestedOffset &&
      page.offset === requestedOffset &&
      page.limit === CLIENT_PAGE_SIZE
    if (!causallyCurrent || requestedOffset === 0 || page.items.length > 0) return

    const targetOffset = getLastClientPageOffset(page.total)
    if (targetOffset === requestedOffset) return
    state.automaticCorrectionUsed = true
    state.expectedAutomaticTarget = targetOffset
    onCorrect(targetOffset)
  }, [collectionKey, locationKey, navigationType, onCorrect, readyPage, requestedOffset])

  return useCallback((targetOffset: number) => {
    const state = stateRef.current
    stateRef.current = newEpisode(
      state.episodeId,
      collectionKey,
      targetOffset,
      locationKey,
      navigationType,
      targetOffset,
    )
  }, [collectionKey, locationKey, navigationType])
}
