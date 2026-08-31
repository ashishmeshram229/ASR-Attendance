/** Microphone selection, level meter and endpointing controls. */

import { useEffect } from 'react'

import { useStore } from '@/store'

export function MicControls() {
  const listening = useStore((s) => s.listening)
  const connection = useStore((s) => s.connection)
  const devices = useStore((s) => s.devices)
  const deviceId = useStore((s) => s.deviceId)
  const levelDb = useStore((s) => s.levelDb)
  const noiseFloorDb = useStore((s) => s.noiseFloorDb)
  const speaking = useStore((s) => s.speaking)
  const peak = useStore((s) => s.peak)
  const settings = useStore((s) => s.settings)
  const toggleListening = useStore((s) => s.toggleListening)
  const setDevice = useStore((s) => s.setDevice)
  const refreshDevices = useStore((s) => s.refreshDevices)
  const updateSettings = useStore((s) => s.updateSettings)

  useEffect(() => {
    void refreshDevices()
  }, [refreshDevices])

  return (
    <section className="card space-y-4 p-4">
      <div className="flex items-center gap-3">
        <button
          type="button"
          onClick={() => void toggleListening()}
          className={listening ? 'btn-bad flex-1' : 'btn-primary flex-1'}
        >
          {listening ? '⏸ Pause' : '🎙 Start listening'}
          <kbd className="kbd">Space</kbd>
        </button>
      </div>

      <div>
        <label
          htmlFor="mic-select"
          className="mb-1 block text-xs uppercase tracking-wider text-slate-500"
        >
          Microphone
        </label>
        <select
          id="mic-select"
          value={deviceId ?? ''}
          onChange={(e) => void setDevice(e.target.value)}
          className="w-full rounded-md border border-slate-700 bg-ink px-3 py-2 text-sm"
        >
          <option value="">System default</option>
          {devices.map((device) => (
            <option key={device.deviceId} value={device.deviceId}>
              {device.label}
            </option>
          ))}
        </select>
        {devices.length === 0 && (
          <p className="mt-1 text-xs text-slate-500">
            Device names appear after you allow microphone access once.
          </p>
        )}
      </div>

      <LevelMeter
        levelDb={levelDb}
        noiseFloorDb={noiseFloorDb}
        speaking={speaking}
        peak={peak}
        listening={listening}
      />

      <p className="text-xs text-slate-500">
        Connection:{' '}
        <span className={connection === 'open' ? 'text-emerald-400' : 'text-slate-400'}>
          {connection}
        </span>
      </p>

      {settings && (
        <div className="space-y-3 border-t border-slate-700/70 pt-3">
          <Slider
            label="Silence before submitting"
            value={settings.silence_timeout_ms}
            min={300}
            max={2000}
            step={50}
            suffix="ms"
            hint="Raise this if it cuts you off between characters."
            onChange={(v) => void updateSettings({ silence_timeout_ms: v })}
          />
          <Slider
            label="Microphone sensitivity"
            value={settings.vad_sensitivity}
            min={0.5}
            max={2.5}
            step={0.1}
            suffix="×"
            hint="Raise it in a quiet room, lower it in a noisy one."
            onChange={(v) => void updateSettings({ vad_sensitivity: v })}
          />
          <Slider
            label="Noise gate"
            value={settings.vad_threshold_db}
            min={3}
            max={25}
            step={1}
            suffix="dB"
            hint="How far above the room's noise floor counts as speech."
            onChange={(v) => void updateSettings({ vad_threshold_db: v })}
          />
        </div>
      )}
    </section>
  )
}

function LevelMeter({
  levelDb,
  noiseFloorDb,
  speaking,
  peak,
  listening,
}: {
  levelDb: number
  noiseFloorDb: number
  speaking: boolean
  peak: number
  listening: boolean
}) {
  // Map -60..0 dBFS onto 0..100%. The server-side level is authoritative;
  // the locally computed peak fills in between server messages so the meter
  // stays smooth.
  const fromDb = Math.max(0, Math.min(100, ((levelDb + 60) / 60) * 100))
  const fromPeak = Math.max(0, Math.min(100, peak * 140))
  const width = listening ? Math.max(fromDb, fromPeak) : 0
  const floor = Math.max(0, Math.min(100, ((noiseFloorDb + 60) / 60) * 100))

  return (
    <div>
      <div className="mb-1 flex items-center justify-between text-xs">
        <span className="uppercase tracking-wider text-slate-500">Input level</span>
        <span className={speaking ? 'font-semibold text-emerald-400' : 'text-slate-500'}>
          {listening ? (speaking ? '● speech' : 'quiet') : 'off'}
        </span>
      </div>
      <div
        className="relative h-3 overflow-hidden rounded-full bg-slate-800"
        role="meter"
        aria-valuenow={Math.round(width)}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-label="Microphone input level"
      >
        <div
          className={`h-full rounded-full ${speaking ? 'bg-emerald-400' : 'bg-slate-500'}`}
          style={{ width: `${width}%` }}
        />
        <div
          className="absolute top-0 h-full w-px bg-amber-400/80"
          style={{ left: `${floor}%` }}
          title="Estimated noise floor"
        />
      </div>
    </div>
  )
}

function Slider({
  label,
  value,
  min,
  max,
  step,
  suffix,
  hint,
  onChange,
}: {
  label: string
  value: number
  min: number
  max: number
  step: number
  suffix: string
  hint?: string
  onChange: (value: number) => void
}) {
  const id = `slider-${label.replace(/\s+/g, '-').toLowerCase()}`
  return (
    <div>
      <div className="flex items-baseline justify-between">
        <label htmlFor={id} className="text-xs text-slate-400">
          {label}
        </label>
        <span className="font-mono text-xs text-slate-300">
          {value}
          {suffix}
        </span>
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
      {hint && <p className="mt-0.5 text-[11px] text-slate-600">{hint}</p>}
    </div>
  )
}
