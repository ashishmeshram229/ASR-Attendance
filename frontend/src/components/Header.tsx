/** Session identity, live count and the offline indicator. */

import { useStore } from '@/store'

export function Header({
  view,
  onChangeView,
}: {
  view: string
  onChangeView: (view: string) => void
}) {
  const session = useStore((s) => s.session)
  const present = useStore((s) => s.present)
  const total = useStore((s) => s.total)
  const asr = useStore((s) => s.systemInfo?.asr)

  const pct = total > 0 ? Math.round((present / total) * 100) : 0

  return (
    <header className="border-b border-slate-800 bg-ink-soft">
      <div className="mx-auto flex max-w-[1600px] flex-wrap items-center gap-4 px-5 py-3">
        <div className="min-w-0">
          <h1 className="truncate text-lg font-bold tracking-tight">
            {session ? session.name : 'Voice Attendance'}
          </h1>
          <p className="text-xs text-slate-500">
            {session?.started_at
              ? new Date(session.started_at + 'Z').toLocaleString()
              : 'No session open'}
          </p>
        </div>

        {session && (
          <div className="flex items-baseline gap-2" aria-live="polite">
            <span className="font-mono text-3xl font-bold text-emerald-300">
              {present}
            </span>
            <span className="font-mono text-xl text-slate-500">/ {total}</span>
            <span className="text-xs text-slate-500">present ({pct}%)</span>
          </div>
        )}

        <nav className="ml-auto flex items-center gap-1" aria-label="Sections">
          {['Attendance', 'Roster', 'Sessions', 'Calibration', 'Settings'].map((item) => (
            <button
              key={item}
              type="button"
              onClick={() => onChangeView(item)}
              aria-current={view === item ? 'page' : undefined}
              className={`rounded-md px-3 py-1.5 text-sm font-medium ${
                view === item
                  ? 'bg-sky-500 text-ink'
                  : 'text-slate-400 hover:bg-slate-700 hover:text-slate-100'
              }`}
            >
              {item}
            </button>
          ))}
        </nav>

        <div
          className="flex items-center gap-2 rounded-full border border-emerald-700/60
                     bg-emerald-950/40 px-3 py-1"
          title={asr?.acceleration ?? 'Local processing'}
        >
          <span className="h-2 w-2 rounded-full bg-emerald-400" aria-hidden />
          <span className="text-xs font-semibold text-emerald-300">LOCAL / OFFLINE</span>
        </div>
      </div>
    </header>
  )
}
