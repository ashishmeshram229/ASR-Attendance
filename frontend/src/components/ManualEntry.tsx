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
  const rollLength = useStore((s) => s.settings?.roll_length ?? 8)
  const [value, setValue] = useState('')

  const complete = value.length === rollLength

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
            e.target.value.toUpperCase().replace(/[^A-Z0-9]/g, '').slice(0, rollLength),
          )
        }
        placeholder={' '.repeat(0) + 'Type roll number'}
        maxLength={rollLength}
        autoComplete="off"
        spellCheck={false}
        className="min-w-0 flex-1 rounded-lg border border-slate-700 bg-ink px-3 py-2
                   font-mono text-xl tracking-[0.2em] placeholder:text-sm
                   placeholder:tracking-normal placeholder:text-slate-600"
      />
      <span className="font-mono text-xs text-slate-500">
        {value.length}/{rollLength}
      </span>
      <button type="submit" className="btn-primary" disabled={!complete}>
        Mark <kbd className="kbd">↵</kbd>
      </button>
    </form>
  )
})

ManualEntry.displayName = 'ManualEntry'
