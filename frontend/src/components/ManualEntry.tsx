/**
 * Manual fallback (section 16).
 *
 * Always present, never behind a menu: if the microphone or the model fails,
 * this is the whole application, and hunting for it mid-class is not an option.
 */

import { forwardRef, useState } from 'react'

import { useStore } from '@/store'

export const ManualEntry = forwardRef<HTMLInputElement>((_props, ref) => {
  const markManual = useStore((s) => s.markManual)
  // Lengths come from the roster, not a setting: a cohort may mix 7- and
  // 8-character roll numbers, and both must be typeable.
  const lengths = useStore((s) => s.rollLengths)
  const [value, setValue] = useState('')

  const maxLength = lengths.length ? Math.max(...lengths) : 16
  const complete = lengths.length
    ? lengths.includes(value.length)
    : value.length >= 4

  return (
    <form
      className="card flex items-center gap-2 p-3"
      onSubmit={(event) => {
        event.preventDefault()
        if (!value) return
        void markManual(value)
        setValue('')
      }}
    >
      <label htmlFor="manual-roll" className="sr-only">
        Type a roll number
      </label>
      <input
        id="manual-roll"
        ref={ref}
        value={value}
        onChange={(e) =>
          setValue(
            e.target.value.toUpperCase().replace(/[^A-Z0-9]/g, '').slice(0, maxLength),
          )
        }
        placeholder={' '.repeat(0) + 'Type roll number'}
        maxLength={maxLength}
        autoComplete="off"
        spellCheck={false}
        className="min-w-0 flex-1 rounded-lg border border-slate-700 bg-ink px-3 py-2
                   font-mono text-xl tracking-[0.2em] placeholder:text-sm
                   placeholder:tracking-normal placeholder:text-slate-600"
      />
      <span
        className={`font-mono text-xs ${complete ? 'text-emerald-400' : 'text-slate-500'}`}
        title={
          lengths.length
            ? `This roster uses ${lengths.join(' and ')}-character roll numbers`
            : undefined
        }
      >
        {value.length}/{lengths.length ? lengths.join('|') : maxLength}
      </span>
      <button type="submit" className="btn-primary" disabled={!complete}>
        Mark <kbd className="kbd">↵</kbd>
      </button>
    </form>
  )
})

ManualEntry.displayName = 'ManualEntry'
