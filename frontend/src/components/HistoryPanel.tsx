/**
 * The register tape: what has just been marked, newest first.
 *
 * This exists because reading a register is a rhythm, not a series of discrete
 * transactions. Between roll numbers the user needs one glance to answer "did
 * that land?" without scanning 244 roster rows for a highlight that has already
 * faded. Undone entries stay visible but greyed, because a row that silently
 * disappears is more alarming than one that is crossed out.
 */

import { useEffect } from 'react'

import { useStore } from '@/store'
import type { HistoryEntry } from '@/store'

const SOURCE_BADGE: Record<HistoryEntry['source'], { label: string; className: string }> = {
  voice: { label: 'voice', className: 'text-slate-500' },
  confirmed: { label: 'confirmed', className: 'text-sky-400' },
  corrected: { label: 'corrected', className: 'text-amber-400' },
  manual: { label: 'typed', className: 'text-slate-400' },
}

export function HistoryPanel() {
  const history = useStore((s) => s.history)
  const undoEntry = useStore((s) => s.undoEntry)
  const loadHistory = useStore((s) => s.loadHistory)
  const session = useStore((s) => s.session)

  useEffect(() => {
    if (session) void loadHistory()
  }, [session?.id, loadHistory])

  const live = history.filter((h) => !h.undone).length

  return (
    <section className="card flex min-h-0 flex-col">
      <div className="flex items-baseline justify-between border-b border-slate-700/70 px-4 py-3">
        <h2 className="text-sm font-semibold text-slate-300">Just marked</h2>
        <span className="font-mono text-xs text-slate-500">{live}</span>
      </div>

      {history.length === 0 ? (
        <p className="px-4 py-6 text-center text-sm text-slate-600">
          Roll numbers appear here as you read them.
        </p>
      ) : (
        <ol className="max-h-72 min-h-0 overflow-y-auto">
          {history.map((item) => (
            <Row key={item.id} item={item} onUndo={() => void undoEntry(item.rollNumber)} />
          ))}
        </ol>
      )}
    </section>
  )
}

function Row({ item, onUndo }: { item: HistoryEntry; onUndo: () => void }) {
  const badge = SOURCE_BADGE[item.source]
  const time = new Date(item.at).toLocaleTimeString([], {
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  })

  return (
    <li
      className={`flex items-center gap-3 border-b border-slate-800 px-4 py-2 last:border-0 ${
        item.undone ? 'opacity-45' : ''
      }`}
    >
      <div className="min-w-0 flex-1">
        <p
          className={`font-mono text-base font-semibold tracking-wide ${
            item.undone ? 'text-slate-500 line-through' : 'text-slate-100'
          }`}
        >
          {item.rollNumber}
        </p>
        {item.name && (
          <p className="truncate text-xs text-slate-500">{item.name}</p>
        )}
      </div>

      <div className="shrink-0 text-right">
        <p className="font-mono text-xs text-slate-500">{time}</p>
        <p className={`text-[11px] ${badge.className}`}>
          {item.undone ? 'undone' : badge.label}
          {!item.undone && item.confidence < 1 && (
            <span className="ml-1 text-slate-600">
              {Math.round(item.confidence * 100)}%
            </span>
          )}
        </p>
      </div>

      {!item.undone && (
        <button
          type="button"
          onClick={onUndo}
          aria-label={`Unmark ${item.rollNumber}`}
          title={`Unmark ${item.rollNumber}`}
          className="shrink-0 rounded px-1.5 py-0.5 text-slate-600 hover:bg-slate-700 hover:text-rose-300"
        >
          ×
        </button>
      )}
    </li>
  )
}
