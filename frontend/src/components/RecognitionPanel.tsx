/**
 * The single most important element on screen.
 *
 * Design constraints, all from the fact that this is read while standing in
 * front of a class:
 *  - The recognised string is the largest thing on the page.
 *  - State is carried by an icon *and* a word *and* a colour, never colour
 *    alone (section 7).
 *  - The confirm / reject / correct actions are always in the same place, so
 *    muscle memory works even when the user is not looking at the screen.
 */

import { useEffect, useRef, useState } from 'react'

import { useStore } from '@/store'
import type { Decision, RecognitionResult } from '@/types'

interface StateStyle {
  label: string
  icon: string
  panel: string
  text: string
  help: string
}

const STATES: Record<Decision, StateStyle> = {
  auto_confirmed: {
    label: 'MARKED',
    icon: '✓',
    panel: 'border-emerald-500 bg-emerald-950/50',
    text: 'text-emerald-300',
    help: 'High confidence — marked automatically',
  },
  needs_confirmation: {
    label: 'CONFIRM?',
    icon: '?',
    panel: 'border-amber-500 bg-amber-950/50',
    text: 'text-amber-300',
    help: 'Press Enter to confirm, Esc to discard',
  },
  ambiguous: {
    label: 'AMBIGUOUS',
    icon: '⚠',
    panel: 'border-amber-500 bg-amber-950/50',
    text: 'text-amber-300',
    help: 'More than one student fits — choose below',
  },
  already_present: {
    label: 'ALREADY PRESENT',
    icon: '✓',
    panel: 'border-sky-500 bg-sky-950/50',
    text: 'text-sky-300',
    help: 'Nothing to do',
  },
  no_match: {
    label: 'NO MATCH',
    icon: '✕',
    panel: 'border-rose-500 bg-rose-950/50',
    text: 'text-rose-300',
    help: 'Say it again, or press M to type it',
  },
  invalid_format: {
    label: 'NOT A ROLL NUMBER',
    icon: '✕',
    panel: 'border-rose-500 bg-rose-950/50',
    text: 'text-rose-300',
    help: 'Expected 8 characters',
  },
  empty: {
    label: 'NOTHING HEARD',
    icon: '·',
    panel: 'border-slate-600 bg-slate-900/50',
    text: 'text-slate-400',
    help: '',
  },
}

export function RecognitionPanel() {
  const current = useStore((s) => s.current)
  const pending = useStore((s) => s.pending)
  const partial = useStore((s) => s.partial)
  const listening = useStore((s) => s.listening)
  const processing = useStore((s) => s.processing)
  const queued = useStore((s) => s.queued)
  const lastLatencyMs = useStore((s) => s.lastLatencyMs)
  const confirmPending = useStore((s) => s.confirmPending)
  const rejectPending = useStore((s) => s.rejectPending)
  const correctPending = useStore((s) => s.correctPending)

  const result = pending ?? current

  // Shown the instant speech ends, before the model has answered. Without this
  // the panel sits on the *previous* roll number while the user is already
  // saying the next one, which reads as the app having missed them.
  if (processing) {
    return (
      <section
        className="card flex min-h-[220px] flex-col items-center justify-center
                   border-2 border-sky-600 bg-sky-950/30 p-8 text-center"
        aria-live="polite"
      >
        <p className="text-xs uppercase tracking-[0.3em] text-sky-400">Recognising</p>
        <div className="mt-4 flex gap-2" aria-hidden>
          {[0, 1, 2].map((i) => (
            <span
              key={i}
              className="h-3 w-3 animate-pulse rounded-full bg-sky-400"
              style={{ animationDelay: `${i * 160}ms` }}
            />
          ))}
        </div>
        <p className="mt-4 text-sm text-slate-400">Keep going — say the next one.</p>
        {queued > 0 && (
          <p className="mt-1 text-xs text-amber-400">{queued} more waiting</p>
        )}
      </section>
    )
  }

  if (!result) {
    return (
      <section
        className="card flex min-h-[220px] flex-col items-center justify-center
                   border-dashed p-8 text-center"
        aria-live="polite"
      >
        {partial ? (
          <>
            <p className="text-xs uppercase tracking-[0.3em] text-slate-500">Hearing</p>
            <p className="mt-3 font-mono text-3xl text-slate-400">{partial}…</p>
          </>
        ) : (
          <>
            <p className="text-5xl" aria-hidden>
              {listening ? '🎙' : '⏸'}
            </p>
            <p className="mt-4 text-lg text-slate-400">
              {listening ? 'Listening — say a roll number' : 'Paused'}
            </p>
            <p className="mt-2 text-sm text-slate-500">
              <kbd className="kbd">Space</kbd> to {listening ? 'pause' : 'start'} ·{' '}
              <kbd className="kbd">M</kbd> to type
            </p>
          </>
        )}
      </section>
    )
  }

  const style = STATES[result.decision] ?? STATES.empty
  const roll = result.candidate?.roll_number ?? (result.normalized || '—')

  return (
    <section
      className={`card border-2 p-6 ${style.panel}`}
      aria-live="assertive"
      aria-atomic="true"
    >
      <div className="flex items-start justify-between gap-4">
        <p className="text-xs uppercase tracking-[0.3em] text-slate-400">Recognised</p>
        <ConfidenceBadge value={result.confidence} />
      </div>

      <p
        className="mt-3 break-all text-center font-mono text-[clamp(2.5rem,9vw,5rem)]
                   font-bold leading-none tracking-wider"
      >
        {roll}
      </p>

      {result.candidate?.name && (
        <p className="mt-2 truncate text-center text-lg text-slate-300">
          {result.candidate.name}
        </p>
      )}

      <p className={`mt-4 text-center text-2xl font-bold ${style.text}`}>
        <span aria-hidden className="mr-2">
          {style.icon}
        </span>
        {style.label}
      </p>

      <p className="mt-1 text-center text-sm text-slate-400">
        {result.reason || style.help}
      </p>

      {pending && (
        <PendingActions
          result={pending}
          onConfirm={confirmPending}
          onReject={rejectPending}
          onCorrect={correctPending}
        />
      )}

      {result.transcript && (
        <p className="mt-4 truncate text-center text-xs text-slate-500">
          heard: “{result.transcript}”
          {lastLatencyMs != null && ` · ${(lastLatencyMs / 1000).toFixed(1)}s`}
          {queued > 0 && <span className="ml-2 text-amber-400">{queued} queued</span>}
        </p>
      )}
    </section>
  )
}

function ConfidenceBadge({ value }: { value: number }) {
  const pct = Math.round(value * 100)
  const tone =
    pct >= 95 ? 'text-emerald-300' : pct >= 80 ? 'text-amber-300' : 'text-rose-300'
  return (
    <p className={`font-mono text-sm font-bold ${tone}`}>
      {pct}% <span className="text-slate-500">confidence</span>
    </p>
  )
}

function PendingActions({
  result,
  onConfirm,
  onReject,
  onCorrect,
}: {
  result: RecognitionResult
  onConfirm: () => void
  onReject: () => void
  onCorrect: (roll: string) => void
}) {
  const [editing, setEditing] = useState(false)
  const [value, setValue] = useState(result.candidate?.roll_number ?? '')
  const inputRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    setEditing(false)
    setValue(result.candidate?.roll_number ?? '')
  }, [result.recognition_id, result.candidate?.roll_number])

  useEffect(() => {
    if (editing) inputRef.current?.select()
  }, [editing])

  return (
    <div className="mt-5 space-y-3">
      {result.alternatives.length > 0 && (
        <div className="flex flex-wrap justify-center gap-2">
          <span className="self-center text-xs uppercase tracking-wider text-slate-500">
            or
          </span>
          {result.alternatives.slice(0, 3).map((alt) => (
            <button
              key={alt.roll_number}
              type="button"
              onClick={() => onCorrect(alt.roll_number)}
              className="btn-ghost font-mono"
            >
              {alt.roll_number}
              <span className="text-xs text-slate-500">
                {Math.round(alt.confidence * 100)}%
              </span>
            </button>
          ))}
        </div>
      )}

      {editing ? (
        <form
          className="flex justify-center gap-2"
          onSubmit={(event) => {
            event.preventDefault()
            onCorrect(value)
          }}
        >
          <input
            ref={inputRef}
            value={value}
            onChange={(e) => setValue(e.target.value.toUpperCase())}
            maxLength={8}
            aria-label="Correct roll number"
            className="w-48 rounded-lg border border-slate-600 bg-ink px-3 py-2
                       text-center font-mono text-xl tracking-widest"
          />
          <button type="submit" className="btn-ok">
            Save
          </button>
          <button type="button" className="btn-ghost" onClick={() => setEditing(false)}>
            Cancel
          </button>
        </form>
      ) : (
        <div className="flex flex-wrap justify-center gap-3">
          <button type="button" className="btn-ok text-base" onClick={onConfirm}>
            ✓ Confirm <kbd className="kbd">Enter</kbd>
          </button>
          <button type="button" className="btn-bad text-base" onClick={onReject}>
            ✕ Reject <kbd className="kbd">Esc</kbd>
          </button>
          <button
            type="button"
            className="btn-ghost text-base"
            onClick={() => setEditing(true)}
          >
            ✎ Correct
          </button>
        </div>
      )}
    </div>
  )
}
