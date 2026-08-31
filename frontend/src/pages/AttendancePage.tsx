/** The main screen: recognition, roster, controls. */

import { useRef } from 'react'

import { DebugPanel } from '@/components/DebugPanel'
import { HistoryPanel } from '@/components/HistoryPanel'
import { ManualEntry } from '@/components/ManualEntry'
import { MicControls } from '@/components/MicControls'
import { RecognitionPanel } from '@/components/RecognitionPanel'
import { RosterTable } from '@/components/RosterTable'
import { useKeyboard } from '@/hooks/useKeyboard'
import { useStore } from '@/store'

export function AttendancePage({ onChangeView }: { onChangeView: (v: string) => void }) {
  const manualRef = useRef<HTMLInputElement>(null)
  const session = useStore((s) => s.session)
  const undoLast = useStore((s) => s.undoLast)
  const resetSession = useStore((s) => s.resetSession)

  useKeyboard(manualRef, Boolean(session))

  if (!session) {
    return (
      <div className="card mx-auto mt-16 max-w-lg p-8 text-center">
        <h2 className="text-xl font-bold">No session open</h2>
        <p className="mt-2 text-slate-400">
          Start a new attendance session, or open a previous one.
        </p>
        <button
          type="button"
          className="btn-primary mt-5"
          onClick={() => onChangeView('Sessions')}
        >
          Go to sessions
        </button>
      </div>
    )
  }

  return (
    <div className="grid min-h-0 flex-1 gap-4 lg:grid-cols-[minmax(0,1fr)_360px]">
      <div className="flex min-h-0 flex-col gap-4">
        <RecognitionPanel />
        <ManualEntry ref={manualRef} />
        <RosterTable />
      </div>

      <aside className="flex min-h-0 flex-col gap-4 overflow-y-auto">
        <HistoryPanel />
        <MicControls />

        <section className="card space-y-2 p-4">
          <button type="button" className="btn-ghost w-full" onClick={() => void undoLast()}>
            ↶ Undo last <kbd className="kbd">U</kbd>
          </button>
          <a
            className="btn-ghost w-full"
            href={`/api/sessions/${session.id}/export?fmt=xlsx`}
            download
          >
            ⬇ Export XLSX
          </a>
          <a
            className="btn-ghost w-full"
            href={`/api/sessions/${session.id}/export?fmt=csv`}
            download
          >
            ⬇ Export CSV
          </a>
          <button
            type="button"
            className="btn-bad w-full"
            onClick={() => {
              if (window.confirm('Clear every mark in this session?')) void resetSession()
            }}
          >
            Reset attendance
          </button>
        </section>

        <ShortcutHelp />
        <DebugPanel />
      </aside>
    </div>
  )
}

function ShortcutHelp() {
  const shortcuts: [string, string][] = [
    ['Space', 'Start / pause listening'],
    ['Enter', 'Confirm the suggestion'],
    ['Esc', 'Reject the suggestion'],
    ['U', 'Undo the last mark'],
    ['M', 'Jump to manual entry'],
    ['R', 'Reprocess the last utterance'],
    ['D', 'Toggle the debug panel'],
  ]
  return (
    <section className="card p-4">
      <h2 className="mb-2 text-sm font-semibold text-slate-300">Keyboard</h2>
      <dl className="space-y-1 text-xs">
        {shortcuts.map(([key, description]) => (
          <div key={key} className="flex items-center justify-between gap-2">
            <dt><kbd className="kbd">{key}</kbd></dt>
            <dd className="text-slate-400">{description}</dd>
          </div>
        ))}
      </dl>
    </section>
  )
}
