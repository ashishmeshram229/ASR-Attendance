/** Transient feedback. Errors persist until dismissed; notices fade. */

import { useEffect } from 'react'

import { useStore } from '@/store'

export function Toasts() {
  const error = useStore((s) => s.error)
  const notice = useStore((s) => s.notice)
  const clearError = useStore((s) => s.clearError)
  const setNotice = useStore((s) => s.setNotice)

  useEffect(() => {
    if (!notice) return
    const timer = window.setTimeout(() => setNotice(null), 2600)
    return () => window.clearTimeout(timer)
  }, [notice, setNotice])

  return (
    <div className="pointer-events-none fixed bottom-4 left-1/2 z-50 w-full max-w-md
                    -translate-x-1/2 space-y-2 px-4">
      {notice && (
        <div
          role="status"
          className="pointer-events-auto rounded-lg border border-slate-600
                     bg-slate-800 px-4 py-2 text-center text-sm shadow-lg"
        >
          {notice}
        </div>
      )}
      {error && (
        <div
          role="alert"
          className="pointer-events-auto flex items-start gap-3 rounded-lg
                     border border-rose-600 bg-rose-950 px-4 py-3 text-sm shadow-lg"
        >
          <span className="flex-1 text-rose-200">{error}</span>
          <button
            type="button"
            onClick={clearError}
            aria-label="Dismiss error"
            className="text-rose-300 hover:text-white"
          >
            ✕
          </button>
        </div>
      )}
    </div>
  )
}
