/**
 * The roster, projected against the current session.
 *
 * Auto-scrolls the highlighted row into view: the whole point of highlighting
 * a student is that the user can glance up and see them, which does not work
 * if the row is 200 pixels below the fold.
 */

import { useEffect, useMemo, useRef, useState } from 'react'

import { useStore } from '@/store'
import type { RosterRow } from '@/types'

type Filter = 'all' | 'present' | 'absent'

export function RosterTable() {
  const rows = useStore((s) => s.rows)
  const highlighted = useStore((s) => s.highlighted)
  const unmark = useStore((s) => s.unmark)

  const [filter, setFilter] = useState<Filter>('all')
  const [query, setQuery] = useState('')
  const highlightRef = useRef<HTMLTableRowElement>(null)

  useEffect(() => {
    highlightRef.current?.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
  }, [highlighted])

  const visible = useMemo(() => {
    const needle = query.trim().toUpperCase()
    return rows.filter((row) => {
      if (filter === 'present' && row.status !== 'present') return false
      if (filter === 'absent' && row.status !== 'absent') return false
      if (!needle) return true
      return (
        row.roll_number.includes(needle) || row.name.toUpperCase().includes(needle)
      )
    })
  }, [rows, filter, query])

  if (rows.length === 0) {
    return (
      <div className="card p-8 text-center text-slate-400">
        No students yet — import a roster to begin.
      </div>
    )
  }

  return (
    <div className="card flex min-h-0 flex-1 flex-col overflow-hidden">
      <div className="flex flex-wrap items-center gap-2 border-b border-slate-700/70 p-3">
        {(['all', 'present', 'absent'] as Filter[]).map((option) => (
          <button
            key={option}
            type="button"
            onClick={() => setFilter(option)}
            aria-pressed={filter === option}
            className={`rounded-md px-3 py-1 text-sm font-semibold capitalize ${
              filter === option
                ? 'bg-sky-500 text-ink'
                : 'bg-ink text-slate-300 hover:bg-slate-700'
            }`}
          >
            {option}
          </button>
        ))}
        <input
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Filter…"
          aria-label="Filter roster"
          className="ml-auto w-40 rounded-md border border-slate-700 bg-ink px-3 py-1
                     text-sm placeholder:text-slate-600"
        />
        <span className="text-xs text-slate-500">{visible.length} shown</span>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto">
        <table className="w-full border-collapse text-left">
          <thead className="sticky top-0 z-10 bg-ink-soft text-xs uppercase tracking-wider text-slate-500">
            <tr>
              <th scope="col" className="px-4 py-2">Roll No</th>
              <th scope="col" className="px-4 py-2">Student</th>
              <th scope="col" className="px-4 py-2 text-right">Status</th>
            </tr>
          </thead>
          <tbody>
            {visible.map((row) => (
              <Row
                key={row.roll_number}
                row={row}
                highlighted={row.roll_number === highlighted}
                rowRef={row.roll_number === highlighted ? highlightRef : undefined}
                onUnmark={() => unmark(row.roll_number)}
              />
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

function Row({
  row,
  highlighted,
  rowRef,
  onUnmark,
}: {
  row: RosterRow
  highlighted: boolean
  rowRef?: React.Ref<HTMLTableRowElement>
  onUnmark: () => void
}) {
  const present = row.status === 'present'
  return (
    <tr
      ref={rowRef}
      className={`border-b border-slate-800 transition-colors ${
        highlighted
          ? 'bg-sky-500/25 ring-2 ring-inset ring-sky-400'
          : present
            ? 'bg-emerald-950/30'
            : ''
      }`}
    >
      <td className="px-4 py-2 font-mono text-base font-semibold tracking-wide">
        {row.roll_number}
      </td>
      <td className="max-w-0 truncate px-4 py-2 text-slate-300">{row.name}</td>
      <td className="whitespace-nowrap px-4 py-2 text-right">
        {present ? (
          <span className="inline-flex items-center gap-2">
            <span className="font-semibold text-emerald-300">
              <span aria-hidden>✓</span> Present
            </span>
            {row.was_corrected && (
              <span
                className="text-xs text-amber-400"
                title="This mark was corrected by hand"
              >
                ✎
              </span>
            )}
            <button
              type="button"
              onClick={onUnmark}
              title={`Unmark ${row.roll_number}`}
              aria-label={`Unmark ${row.roll_number}`}
              className="rounded px-1.5 text-slate-500 hover:bg-slate-700 hover:text-rose-300"
            >
              ×
            </button>
          </span>
        ) : (
          <span className="text-slate-600">—</span>
        )}
      </td>
    </tr>
  )
}
