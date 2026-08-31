/**
 * Observability (section 33).
 *
 * Collapsed by default: during attendance this is noise. When something goes
 * wrong, it is the difference between "the app is broken" and "the ASR heard
 * a Q and the roster has no Q in that position".
 */

import { useStore } from '@/store'

export function DebugPanel() {
  const open = useStore((s) => s.debugOpen)
  const setOpen = useStore((s) => s.setDebugOpen)
  const current = useStore((s) => s.current)
  const history = useStore((s) => s.history)

  return (
    <section className="card">
      <button
        type="button"
        onClick={() => setOpen(!open)}
        aria-expanded={open}
        className="flex w-full items-center justify-between px-4 py-3 text-left"
      >
        <span className="text-sm font-semibold text-slate-300">Debug</span>
        <span className="text-xs text-slate-500">{open ? 'hide ▲' : 'show ▼'}</span>
      </button>

      {open && (
        <div className="space-y-4 border-t border-slate-700/70 p-4 text-sm">
          {current ? (
            <>
              <Field label="Raw ASR" value={current.transcript || '(nothing)'} mono />
              <Field label="Normalised" value={current.normalized || '(empty)'} mono />

              <div>
                <p className="mb-1 text-xs uppercase tracking-wider text-slate-500">
                  Character lattice
                </p>
                <div className="flex flex-wrap gap-1">
                  {current.lattice.map((position, index) => (
                    <div
                      key={index}
                      className="rounded border border-slate-700 bg-ink px-2 py-1
                                 text-center font-mono text-xs"
                    >
                      {Object.entries(position).map(([ch, weight]) => (
                        <div key={ch} className={weight > 0.5 ? 'text-slate-100' : 'text-slate-500'}>
                          {ch} {(weight * 100).toFixed(0)}%
                        </div>
                      ))}
                    </div>
                  ))}
                  {current.lattice.length === 0 && (
                    <span className="text-slate-600">empty</span>
                  )}
                </div>
              </div>

              <div>
                <p className="mb-1 text-xs uppercase tracking-wider text-slate-500">
                  Candidates
                </p>
                <table className="w-full text-xs">
                  <thead className="text-slate-500">
                    <tr>
                      <th className="text-left font-normal">roll</th>
                      <th className="text-right font-normal">fit</th>
                      <th className="text-right font-normal">posterior</th>
                      <th className="text-right font-normal">confidence</th>
                    </tr>
                  </thead>
                  <tbody className="font-mono">
                    {[current.candidate, ...current.alternatives]
                      .filter(Boolean)
                      .map((candidate, index) => (
                        <tr key={candidate!.roll_number + index}>
                          <td className={index === 0 ? 'text-slate-100' : 'text-slate-400'}>
                            {candidate!.roll_number}
                          </td>
                          <td className="text-right text-slate-400">
                            {candidate!.fit.toFixed(3)}
                          </td>
                          <td className="text-right text-slate-400">
                            {candidate!.posterior.toFixed(3)}
                          </td>
                          <td className="text-right text-slate-200">
                            {candidate!.confidence.toFixed(3)}
                          </td>
                        </tr>
                      ))}
                  </tbody>
                </table>
              </div>

              <div className="grid grid-cols-2 gap-2 text-xs">
                <Field label="Decision" value={current.decision} />
                <Field label="Margin" value={current.margin.toFixed(3)} />
                <Field label="Evidence" value={current.evidence.toFixed(3)} />
                <Field label="Latency" value={`${current.latency_ms ?? '—'} ms`} />
                <Field label="Engine" value={current.asr_engine ?? '—'} />
                <Field label="Model" value={current.asr_model ?? '—'} />
              </div>

              {(current.unknown_tokens.length > 0 || current.dropped_tokens.length > 0) && (
                <div className="text-xs">
                  {current.unknown_tokens.length > 0 && (
                    <p className="text-amber-400">
                      unknown: {current.unknown_tokens.join(', ')}
                    </p>
                  )}
                  {current.dropped_tokens.length > 0 && (
                    <p className="text-slate-500">
                      dropped: {current.dropped_tokens.join(', ')}
                    </p>
                  )}
                </div>
              )}
            </>
          ) : (
            <p className="text-slate-500">No recognition yet.</p>
          )}

          {history.length > 1 && (
            <div>
              <p className="mb-1 text-xs uppercase tracking-wider text-slate-500">
                Recent
              </p>
              <ul className="space-y-1 font-mono text-xs">
                {history.slice(0, 8).map((entry, index) => (
                  <li key={entry.result.recognition_id + index} className="flex gap-2">
                    <span className="w-20 shrink-0 text-slate-200">
                      {entry.result.candidate?.roll_number ?? '—'}
                    </span>
                    <span className="w-14 shrink-0 text-slate-500">
                      {(entry.result.confidence * 100).toFixed(0)}%
                    </span>
                    <span className="truncate text-slate-600">
                      {entry.result.transcript}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </section>
  )
}

function Field({ label, value, mono }: { label: string; value: string; mono?: boolean }) {
  return (
    <div>
      <p className="text-xs uppercase tracking-wider text-slate-500">{label}</p>
      <p className={`break-all ${mono ? 'font-mono' : ''} text-slate-200`}>{value}</p>
    </div>
  )
}
