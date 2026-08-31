/**
 * Global keyboard shortcuts (section 26).
 *
 * The rule that makes this usable: shortcuts are suppressed while the user is
 * typing in a field. Otherwise pressing "M" to type a roll number would
 * immediately re-trigger the manual-entry shortcut on the next character.
 */

import { useEffect, type RefObject } from 'react'

import { useStore } from '@/store'

function isTyping(target: EventTarget | null): boolean {
  const element = target as HTMLElement | null
  if (!element) return false
  const tag = element.tagName
  return (
    tag === 'INPUT' ||
    tag === 'TEXTAREA' ||
    tag === 'SELECT' ||
    element.isContentEditable
  )
}

export function useKeyboard(manualRef: RefObject<HTMLInputElement>, enabled: boolean) {
  const store = useStore

  useEffect(() => {
    if (!enabled) return

    const handler = (event: KeyboardEvent) => {
      const state = store.getState()
      const typing = isTyping(event.target)

      // Escape works everywhere: it is the "get me out of this" key.
      if (event.key === 'Escape') {
        if (state.pending) {
          event.preventDefault()
          state.rejectPending()
        } else if (typing) {
          ;(event.target as HTMLElement).blur()
        }
        return
      }

      if (event.key === 'Enter' && !typing && state.pending) {
        event.preventDefault()
        void state.confirmPending()
        return
      }

      if (typing || event.metaKey || event.ctrlKey || event.altKey) return

      switch (event.key.toLowerCase()) {
        case ' ':
          event.preventDefault()
          void state.toggleListening()
          break
        case 'u':
          event.preventDefault()
          void state.undoLast()
          break
        case 'm':
          event.preventDefault()
          manualRef.current?.focus()
          break
        case 'r':
          event.preventDefault()
          void state.reprocessLast()
          break
        case 'd':
          event.preventDefault()
          state.setDebugOpen(!state.debugOpen)
          break
        default:
          break
      }
    }

    window.addEventListener('keydown', handler)
    return () => window.removeEventListener('keydown', handler)
  }, [store, manualRef, enabled])
}
