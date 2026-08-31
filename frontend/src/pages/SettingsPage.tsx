/** Thresholds, model selection, privacy and learned confusions. */

import { useEffect, useState } from 'react'

import { api } from '@/services/api'
import { useStore } from '@/store'

export function SettingsPage() {
  const settings = useStore((s) => s.settings)
  const info = useStore((s) => s.systemInfo)
  const updateSettings = useStore((s) => s.updateSettings)
  const setNotice = useStore((s) => s.setNotice)

  const [confusions, setConfusions] = useState<
    { true_char: string; heard_char: string; count: number; prior: number; posterior: number }[]
  >([])

  useEffect(() => {
    void (async () => {
      const status = await api.personalizationStatus()
      setConfusions(status.learned_confusions)
    })()
  }, [])

  if (!settings || !info) return <p className="p-8 text-slate-400">Loading…</p>

  return (
    <div className="mx-auto w-full max-w-3xl space-y-4">
      <section className="card p-5">
        <h2 className="text-lg font-bold">Confidence policy</h2>
        <p className="mt-1 text-sm text-slate-400">
          Marking the wrong student is worse than asking. Raise the automatic
          threshold if you ever see a wrong mark; lower it if you are confirming
          too often. The defaults were chosen by sweeping the evaluation set, not
          by guessing — rerun{' '}
          <code className="font-mono text-xs">scripts/eval_matching.py --sweep</code>{' '}
          after changing them.
        </p>

        <div className="mt-4 space-y-4">
          <Range
            label="Mark automatically at or above"
            value={settings.auto_confirm_threshold}
            min={0.8}
            max={1}
            step={0.01}
            format={(v) => `${(v * 100).toFixed(0)}%`}
            onChange={(v) => void updateSettings({ auto_confirm_threshold: v })}
          />
          <Range
            label="Ask for confirmation at or above"
            value={settings.confirm_threshold}
            min={0.4}
            max={0.95}
            step={0.01}
            format={(v) => `${(v * 100).toFixed(0)}%`}
            onChange={(v) => void updateSettings({ confirm_threshold: v })}
          />
          <Range
            label="Minimum lead over the runner-up"
            value={settings.min_margin}
            min={0}
            max={0.6}
            step={0.01}
            format={(v) => `${(v * 100).toFixed(0)}%`}
            onChange={(v) => void updateSettings({ min_margin: v })}
          />
          <Toggle
            label="Allow automatic marking"
            hint="Turn off to confirm every single student by hand."
            checked={settings.auto_confirm_enabled}
            onChange={(v) => void updateSettings({ auto_confirm_enabled: v })}
          />
        </div>
      </section>

      <section className="card p-5">
        <h2 className="text-lg font-bold">Speech model</h2>
        <p className="mt-1 text-sm text-slate-400">
          Running on <strong>{info.asr.acceleration}</strong> ·{' '}
          {info.platform.chip}
        </p>
        {info.asr.error && (
          <p className="mt-2 rounded-lg border border-amber-700 bg-amber-950/40 p-3 text-sm text-amber-200">
            {info.asr.error} — manual entry still works.
          </p>
        )}

        <div className="mt-4 space-y-2">
          {info.models.map((model) => (
            <label
              key={model.size}
              className={`flex cursor-pointer items-center gap-3 rounded-lg border p-3 ${
                settings.asr_model_size === model.size
                  ? 'border-sky-500 bg-sky-950/40'
                  : 'border-slate-700'
              }`}
            >
              <input
                type="radio"
                name="model"
                checked={settings.asr_model_size === model.size}
                onChange={() => {
                  void updateSettings({ asr_model_size: model.size })
                  setNotice('Model will reload — the first utterance may be slow')
                }}
                className="accent-sky-400"
              />
              <span className="flex-1">
                <span className="font-semibold">
                  {model.label}
                  {model.recommended && (
                    <span className="ml-2 rounded bg-emerald-900 px-1.5 py-0.5 text-[10px] uppercase text-emerald-300">
                      recommended
                    </span>
                  )}
                </span>
                <span className="block text-xs text-slate-400">
                  {model.speed} · {model.accuracy} accuracy · ~{model.download_mb} MB
                  download · ~{model.ram_mb} MB RAM
                </span>
              </span>
            </label>
          ))}
        </div>
      </section>

      <section className="card p-5">
        <h2 className="text-lg font-bold">Privacy</h2>
        <dl className="mt-3 space-y-2 text-sm">
          <Row label="Where audio is processed" value="On this machine only" />
          <Row label="Network calls during attendance" value={info.privacy.network_calls} />
          <Row label="Database" value={info.privacy.database} mono />
          <Row label="Calibration recordings" value={info.privacy.calibration_dir} mono />
        </dl>
        <div className="mt-4">
          <Toggle
            label="Store raw audio of every utterance"
            hint="Off by default. Only turn this on to debug a recognition problem; recordings are written to the audio folder above and are never uploaded."
            checked={settings.store_raw_audio}
            onChange={(v) => void updateSettings({ store_raw_audio: v })}
          />
        </div>
      </section>

      <section className="card p-5">
        <h2 className="text-lg font-bold">Personalisation</h2>
        <Toggle
          label="Learn from my corrections"
          hint="Every correction updates the character confusion model for future sessions."
          checked={settings.personalization_enabled}
          onChange={(v) => void updateSettings({ personalization_enabled: v })}
        />

        {confusions.length > 0 ? (
          <table className="mt-4 w-full text-left font-mono text-xs">
            <thead className="text-slate-500">
              <tr>
                <th className="py-1 font-normal">said</th>
                <th className="py-1 font-normal">heard</th>
                <th className="py-1 text-right font-normal">times</th>
                <th className="py-1 text-right font-normal">prior</th>
                <th className="py-1 text-right font-normal">learned</th>
              </tr>
            </thead>
            <tbody>
              {confusions.map((c, i) => (
                <tr key={i} className="border-t border-slate-800">
                  <td className="py-1 text-slate-200">{c.true_char}</td>
                  <td className="py-1 text-slate-200">{c.heard_char}</td>
                  <td className="py-1 text-right text-slate-400">{c.count}</td>
                  <td className="py-1 text-right text-slate-500">{c.prior.toFixed(3)}</td>
                  <td className="py-1 text-right text-sky-300">{c.posterior.toFixed(3)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <p className="mt-3 text-sm text-slate-500">
            Nothing learned yet — corrections you make during attendance will appear here.
          </p>
        )}

        <button
          type="button"
          className="btn-ghost mt-4"
          onClick={async () => {
            if (window.confirm('Forget everything learned from corrections?')) {
              await api.clearPersonalization()
              setConfusions([])
              setNotice('Personalisation reset')
            }
          }}
        >
          Reset what has been learned
        </button>
      </section>
    </div>
  )
}

function Range({
  label,
  value,
  min,
  max,
  step,
  format,
  onChange,
}: {
  label: string
  value: number
  min: number
  max: number
  step: number
  format: (value: number) => string
  onChange: (value: number) => void
}) {
  const id = `range-${label.replace(/\s+/g, '-').toLowerCase()}`
  return (
    <div>
      <div className="flex items-baseline justify-between">
        <label htmlFor={id} className="text-sm text-slate-300">
          {label}
        </label>
        <span className="font-mono text-sm text-sky-300">{format(value)}</span>
      </div>
      <input
        id={id}
        type="range"
        min={min}
        max={max}
        step={step}
        value={value}
        onChange={(e) => onChange(Number(e.target.value))}
        className="mt-1 w-full accent-sky-400"
      />
    </div>
  )
}

function Toggle({
  label,
  hint,
  checked,
  onChange,
}: {
  label: string
  hint?: string
  checked: boolean
  onChange: (value: boolean) => void
}) {
  return (
    <label className="flex cursor-pointer items-start gap-3">
      <input
        type="checkbox"
        checked={checked}
        onChange={(e) => onChange(e.target.checked)}
        className="mt-1 h-4 w-4 accent-sky-400"
      />
      <span>
        <span className="text-sm text-slate-200">{label}</span>
        {hint && <span className="block text-xs text-slate-500">{hint}</span>}
      </span>
    </label>
  )
}

function Row({ label, value, mono }: { label: string; value: string; mono?: boolean }) {
  return (
    <div className="flex flex-wrap justify-between gap-2">
      <dt className="text-slate-400">{label}</dt>
      <dd className={`${mono ? 'font-mono text-xs' : ''} text-slate-200`}>{value}</dd>
    </div>
  )
}
