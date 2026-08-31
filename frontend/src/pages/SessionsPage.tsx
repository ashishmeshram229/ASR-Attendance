/** Start a new session, or reopen a previous one. */

import { useEffect, useState } from 'react'

import { api } from '@/services/api'
import { useStore } from '@/store'

export function SessionsPage({ onChangeView }: { onChangeView: (v: string) => void }) {
  const groups = useStore((s) => s.groups)
  const sessions = useStore((s) => s.sessions)
  const startSession = useStore((s) => s.startSession)
  const openSession = useStore((s) => s.openSession)
  const refreshSessions = useStore((s) => s.refreshSessions)
  const setNotice = useStore((s) => s.setNotice)

  const [name, setName] = useState('')
  const [groupId, setGroupId] = useState<number | null>(null)

  useEffect(() => {
    if (groupId == null && groups.length > 0) setGroupId(groups[0].id)
  }, [groups, groupId])

  useEffect(() => {
    if (!name) {
      const today = new Date().toISOString().slice(0, 10)
      const group = groups.find((g) => g.id === groupId)
      if (group) setName(`${today} ${group.name}`)
    }
  }, [groupId, groups, name])

  if (groups.length === 0) {
    return (
      <div className="card mx-auto mt-16 max-w-lg p-8 text-center">
        <h2 className="text-xl font-bold">No roster yet</h2>
        <p className="mt-2 text-slate-400">Import a roster before starting a session.</p>
        <button
          type="button"
          className="btn-primary mt-5"
          onClick={() => onChangeView('Roster')}
        >
          Import a roster
        </button>
      </div>
    )
  }

  return (
    <div className="mx-auto w-full max-w-3xl space-y-4">
      <section className="card p-5">
        <h2 className="text-lg font-bold">New session</h2>
        <form
          className="mt-3 flex flex-wrap gap-2"
          onSubmit={async (event) => {
            event.preventDefault()
            if (groupId == null) return
            await startSession(name || 'Attendance', groupId)
            onChangeView('Attendance')
          }}
        >
          <select
            value={groupId ?? ''}
            onChange={(e) => setGroupId(Number(e.target.value))}
            aria-label="Roster"
            className="rounded-md border border-slate-700 bg-ink px-3 py-2 text-sm"
          >
            {groups.map((group) => (
              <option key={group.id} value={group.id}>
                {group.name} ({group.student_count})
              </option>
            ))}
          </select>
          <input
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="Session name"
            aria-label="Session name"
            className="min-w-0 flex-1 rounded-md border border-slate-700 bg-ink px-3 py-2"
          />
          <button type="submit" className="btn-primary">
            Start
          </button>
        </form>
      </section>

      <section className="card p-5">
        <h2 className="text-lg font-bold">Previous sessions</h2>
        {sessions.length === 0 ? (
          <p className="mt-2 text-sm text-slate-500">Nothing yet.</p>
        ) : (
          <ul className="mt-3 divide-y divide-slate-800">
            {sessions.map((session) => (
              <li key={session.id} className="flex flex-wrap items-center gap-3 py-3">
                <div className="min-w-0 flex-1">
                  <p className="truncate font-semibold">{session.name}</p>
                  <p className="text-xs text-slate-500">
                    {session.started_at
                      ? new Date(session.started_at + 'Z').toLocaleString()
                      : ''}
                    {session.ended_at ? ' · ended' : ' · open'}
                  </p>
                </div>
                <span className="font-mono text-sm text-emerald-300">
                  {session.present_count}/{session.total_count}
                </span>
                <a
                  className="btn-ghost"
                  href={api.exportUrl(session.id, 'xlsx')}
                  download
                >
                  XLSX
                </a>
                <button
                  type="button"
                  className="btn-primary"
                  onClick={async () => {
                    await openSession(session.id)
                    onChangeView('Attendance')
                  }}
                >
                  Open
                </button>
                <button
                  type="button"
                  aria-label={`Delete ${session.name}`}
                  className="text-slate-500 hover:text-rose-300"
                  onClick={async () => {
                    if (window.confirm(`Delete “${session.name}” and its attendance?`)) {
                      await api.deleteSession(session.id)
                      await refreshSessions()
                      setNotice('Session deleted')
                    }
                  }}
                >
                  ✕
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  )
}
