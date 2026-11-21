import { useEffect, useRef, type MouseEvent, type RefObject } from 'react'

const fields = 'textarea:not(:disabled), input:not(:disabled):not([type="hidden"]), select:not(:disabled)'
const controls = `button:not(:disabled), ${fields}`

// Keyboard and focus contract of the Trading windows (create offer, chat management, common text):
// the page behind is locked from scrolling, focus starts inside, Tab stays inside, Escape and a press on the backdrop
// ask the window to close, and focus goes back to the trigger afterwards.
// `onRequestClose` is the window's own close handler with its checks (busy lock, file work, ...): the keys and the
// backdrop never close a window whose close button would refuse. The latest handler is read when the key is
// pressed, so a changing handler does not restart the effect and re-capture focus.
export function useModalFocus({
  open,
  containerRef,
  returnFocusRef,
  onRequestClose,
}: {
  open: boolean
  containerRef: RefObject<HTMLElement | null>
  returnFocusRef: RefObject<HTMLElement | null>
  onRequestClose: () => void
}) {
  const requestClose = useRef(onRequestClose)
  requestClose.current = onRequestClose
  useEffect(() => {
    if (!open) return
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null
    const overflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    const frame = requestAnimationFrame(() => {
      const container = containerRef.current
      if (container && !container.contains(document.activeElement))
        (container.querySelector<HTMLElement>(fields) ?? container.querySelector<HTMLElement>(controls))?.focus()
    })
    const keys = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        requestClose.current()
        return
      }
      if (event.key !== 'Tab') return
      const container = containerRef.current
      const items = Array.from(container?.querySelectorAll<HTMLElement>(controls) ?? [])
      if (!items.length) {
        event.preventDefault()
        return
      }
      const first = items[0]
      const last = items[items.length - 1]
      const outside = !container?.contains(document.activeElement)
      if (event.shiftKey && (document.activeElement === first || outside)) {
        event.preventDefault()
        last.focus()
      } else if (!event.shiftKey && (document.activeElement === last || outside)) {
        event.preventDefault()
        first.focus()
      }
    }
    window.addEventListener('keydown', keys)
    return () => {
      cancelAnimationFrame(frame)
      document.body.style.overflow = overflow
      window.removeEventListener('keydown', keys)
      if (previous?.isConnected && previous !== document.body) previous.focus()
      // The trigger may be a new element by now (the create button is unmounted while its window is open), so the
      // ref is read here, not when the window opened.
      // eslint-disable-next-line react-hooks/exhaustive-deps
      else returnFocusRef.current?.focus()
    }
  }, [open, containerRef, returnFocusRef])
  return {
    onBackdropMouseDown: (event: MouseEvent<HTMLElement>) => {
      if (event.target === event.currentTarget) requestClose.current()
    },
  }
}
