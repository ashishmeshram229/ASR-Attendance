/**
 * Voice calibration and the base-vs-personalised comparison.
 *
 * The honest framing matters here: this is not model fine-tuning, and the page
 * says so. It measures whether personalisation helped and reports the answer
 * either way.
 */

import { useEffect, useState } from 'react'

import { api } from '@/services/api'
import { recordClip } from '@/services/audio'
import { useStore } from '@/store'
import type { CalibrationPrompt, EvaluationMetrics } from '@/types'

const CLIP_MS = 3200

export function CalibrationPage() {
  const session = useStore((s) => s.session)
  const groups = useStore((s) => s.groups)
  const deviceId = useStore((s) => s.deviceId)
  const setNotice = useStore((s) => s.setNotice)

  const groupId = session?.roster_group_id ?? groups[0]?.id ?? null

  const [prompts, setPrompts] = useState<CalibrationPrompt[]>([])
  const [index, setIndex] = useState(0)
  const [recording, setRecording] = useState(false)
  const [last, setLast] = useState<{ expected: string; heard: string; ok: boolean } | null>(null)
  const [status, setStatus] = useState<{ corrections: number; samples: number } | null>(null)
  const [metrics, setMetrics] = useState<EvaluationMetrics[] | null>(null)

  useEffect(() => {
    if (groupId == null) return
    void (async () => {
      setPrompts(await api.calibrationPrompts(groupId))
      const s = await api.personalizationStatus()
      setStatus({ corrections: s.corrections, samples: s.calibration_samples })
    })()
  }, [groupId])

  const prompt = prompts[index]

  async function record() {
    if (!prompt || recording) return
    setRecording(true)
    try {
      const clip = await recordClip(deviceId, CLIP_MS)
      const result = await api.submitCalibration(prompt.text, prompt.kind, clip)
      setLast({ expected: result.expected, heard: result.normalized, ok: result.correct })
      setIndex((i) => Math.min(i + 1, prompts.length - 1))
      const s = await api.personalizationStatus()
      setStatus({ corrections: s.corrections, samples: s.calibration_samples })
    } catch (error) {
      setNotice(`Calibration failed: ${(error as Error).message}`)
    } finally {
      setRecording(false)
    }
  }

  return (
    <div className="mx-auto w-full max-w-3xl space-y-4">
      <section className="card p-5">
        <h2 className="text-lg font-bold">Voice calibration</h2>
        <p className="mt-1 text-sm text-slate-400">
          Read each prompt aloud. Nothing is retrained — each recording is
          transcribed once, and the difference between what you said and what
          came back becomes evidence for the character confusion model. That is
          why it takes minutes rather than hours.
        </p>

        {prompt ? (
          <>
            <div className="mt-6 rounded-xl border border-slate-700 bg-ink p-8 text-center">
              <p className="text-xs uppercase tracking-[0.3em] text-slate-500">
                {prompt.kind} · {index + 1} of {prompts.length}
              </p>
              <p className="mt-3 font-mono text-4xl font-bold tracking-[0.25em]">
                {prompt.text}
              </p>
            </div>

            <div className="mt-4 flex flex-wrap gap-3">
              <button
                type="button"
                className="btn-primary flex-1"
                onClick={() => void record()}
                disabled={recording}
              >
                {recording ? `● Recording ${CLIP_MS / 1000}s…` : '🎙 Record'}
              </button>
              <button
                type="button"
                className="btn-ghost"
                onClick={() => setIndex((i) => Math.max(0, i - 1))}
                disabled={index === 0}
              >
                ← Back
              </button>
              <button
                type="button"
                className="btn-ghost"
                onClick={() => setIndex((i) => Math.min(prompts.length - 1, i + 1))}
              >
                Skip →
              </button>
            </div>

            {last && (
              <p
                className={`mt-3 text-center font-mono text-sm ${
                  last.ok ? 'text-emerald-300' : 'text-amber-300'
                }`}
              >
                {last.ok ? '✓' : '≠'} said {last.expected} · heard {last.heard}
              </p>
            )}
          </>
        ) : (
          <p className="mt-4 text-sm text-slate-500">
            {groupId == null
              ? 'Import a roster first.'
              : 'Loading prompts…'}
          </p>
        )}
      </section>

      <section className="card p-5">
        <h2 className="text-lg font-bold">Does personalisation actually help?</h2>
        <p className="mt-1 text-sm text-slate-400">
          Splits your recordings so the personalised model is evaluated on samples
          it never learned from. If it does not help, this will say so.
        </p>
        {status && (
          <p className="mt-2 text-xs text-slate-500">
            {status.samples} calibration sample(s) · {status.corrections} correction(s)
            recorded
          </p>
        )}

        <div className="mt-4 flex gap-2">
          <button
            type="button"
            className="btn-primary"
            disabled={groupId == null}
            onClick={async () => {
              if (groupId == null) return
              try {
                setMetrics(await api.evaluateCalibration(groupId))
              } catch (error) {
                setNotice((error as Error).message)
              }
            }}
          >
            Run comparison
          </button>
          <button
            type="button"
            className="btn-ghost"
            onClick={async () => {
              if (window.confirm('Delete all calibration recordings and audio files?')) {
                const result = await api.clearCalibration()
                setNotice(`Removed ${result.audio_files_removed} audio file(s)`)
                setMetrics(null)
              }
            }}
          >
            Delete calibration data
          </button>
        </div>

        {metrics && <MetricsTable metrics={metrics} />}
      </section>
    </div>
  )
}

function MetricsTable({ metrics }: { metrics: EvaluationMetrics[] }) {
  const rows: [string, (m: EvaluationMetrics) => string][] = [
    ['Samples', (m) => String(m.samples)],
    ['Exact roll accuracy', (m) => pct(m.exact_accuracy)],
    ['Character accuracy', (m) => pct(m.character_accuracy)],
    ['Auto-accept rate', (m) => pct(m.auto_accept_rate)],
    ['Auto-accept accuracy', (m) => pct(m.auto_accept_accuracy)],
    ['False accept rate', (m) => pct(m.false_accept_rate)],
  ]
  const delta =
    metrics.length === 2 ? metrics[1].exact_accuracy - metrics[0].exact_accuracy : 0

  return (
    <div className="mt-4">
      <table className="w-full text-left text-sm">
        <thead className="text-xs uppercase text-slate-500">
          <tr>
            <th className="py-2 font-normal">Metric</th>
            {metrics.map((m) => (
              <th key={m.label} className="py-2 text-right font-normal">
                {m.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="font-mono">
          {rows.map(([label, get]) => (
            <tr key={label} className="border-t border-slate-800">
              <td className="py-1.5 font-sans text-slate-400">{label}</td>
              {metrics.map((m) => (
                <td key={m.label} className="py-1.5 text-right">
                  {get(m)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>

      {metrics.length === 2 && (
        <p
          className={`mt-3 text-sm ${
            Math.abs(delta) <= 0.02
              ? 'text-slate-400'
              : delta > 0
                ? 'text-emerald-300'
                : 'text-amber-300'
          }`}
        >
          {Math.abs(delta) <= 0.02
            ? `No meaningful difference (${(delta * 100).toFixed(1)} pp on ${metrics[0].samples} samples — below the noise floor).`
            : delta > 0
              ? `Personalisation improved exact accuracy by ${(delta * 100).toFixed(1)} pp.`
              : `Personalisation performed ${Math.abs(delta * 100).toFixed(1)} pp worse here — keep the base model.`}
        </p>
      )}
    </div>
  )
}

function pct(value: number): string {
  return `${(value * 100).toFixed(1)}%`
}
