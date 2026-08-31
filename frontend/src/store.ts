/**
 * Application state.
 *
 * All recognition, attendance and audio logic lives here rather than in
 * components, so the UI layer is presentation only and the interesting
 * behaviour has one place to live.
 */

import { create } from 'zustand'

import { api } from '@/services/api'
import { AudioCapture, type MicDevice } from '@/services/audio'
import type {
  AppSettings,
  AttendanceSession,
  RecognitionResult,
  RosterGroup,
  RosterRow,
  ServerEvent,
  SystemInfo,
} from '@/types'

export type ConnectionState = 'idle' | 'connecting' | 'open' | 'closed' | 'error'

interface HistoryEntry {
  result: RecognitionResult
  at: number
}

interface State {
  // -- reference data
  groups: RosterGroup[]
  sessions: AttendanceSession[]
  systemInfo: SystemInfo | null
  settings: AppSettings | null

  // -- active session
  session: AttendanceSession | null
  rows: RosterRow[]
  present: number
  total: number

  // -- live recognition
  listening: boolean
  connection: ConnectionState
  partial: string
  current: RecognitionResult | null
  /** Set when the user must confirm, reject or correct before anything is marked. */
  pending: RecognitionResult | null
  highlighted: string | null
  history: HistoryEntry[]
  levelDb: number
  noiseFloorDb: number
  speaking: boolean
  peak: number

  // -- ui
  devices: MicDevice[]
  deviceId: string | undefined
  error: string | null
  notice: string | null
  debugOpen: boolean
  busy: boolean

  // -- actions
  bootstrap: () => Promise<void>
  refreshGroups: () => Promise<void>
  refreshSessions: () => Promise<void>
  openSession: (id: number) => Promise<void>
  startSession: (name: string, groupId: number) => Promise<void>
  refreshRows: () => Promise<void>

  startListening: () => Promise<void>
  stopListening: () => Promise<void>
  toggleListening: () => Promise<void>

  confirmPending: () => Promise<void>
  rejectPending: () => void
  correctPending: (roll: string) => Promise<void>
  markManual: (roll: string) => Promise<void>
  undoLast: () => Promise<void>
  unmark: (roll: string) => Promise<void>
  resetSession: () => Promise<void>
  reprocessLast: () => Promise<void>

  setDevice: (deviceId: string) => Promise<void>
  refreshDevices: () => Promise<void>
  updateSettings: (patch: Partial<AppSettings>) => Promise<void>
  setDebugOpen: (open: boolean) => void
  clearError: () => void
  setNotice: (text: string | null) => void
}

let socket: WebSocket | null = null
let capture: AudioCapture | null = null
let highlightTimer: number | null = null

export const useStore = create<State>((set, get) => ({
  groups: [],
  sessions: [],
  systemInfo: null,
  settings: null,

  session: null,
  rows: [],
  present: 0,
  total: 0,

  listening: false,
  connection: 'idle',
  partial: '',
  current: null,
  pending: null,
  highlighted: null,
  history: [],
  levelDb: -120,
  noiseFloorDb: -60,
  speaking: false,
  peak: 0,

  devices: [],
  deviceId: undefined,
  error: null,
  notice: null,
  debugOpen: false,
  busy: false,

  // ---------------------------------------------------------------- boot --
  async bootstrap() {
    try {
      const [info, groups, sessions] = await Promise.all([
        api.systemInfo(),
        api.groups(),
        api.sessions(),
      ])
      set({ systemInfo: info, settings: info.settings, groups, sessions })
      if (AudioCapture.supported()) {
        set({ devices: await AudioCapture.devices() })
      }
    } catch (error) {
      set({ error: `Could not reach the backend: ${(error as Error).message}` })
    }
  },

  async refreshGroups() {
    set({ groups: await api.groups() })
  },

  async refreshSessions() {
    set({ sessions: await api.sessions() })
  },

  async openSession(id) {
    set({ busy: true })
    try {
      const summary = await api.session(id)
      set({
        session: summary.session,
        rows: summary.rows,
        present: summary.present,
        total: summary.total,
        current: null,
        pending: null,
        highlighted: null,
      })
      socket?.send(JSON.stringify({ action: 'session', session_id: id }))
    } finally {
      set({ busy: false })
    }
  },

  async startSession(name, groupId) {
    const session = await api.createSession(name, groupId)
    await get().refreshSessions()
    await get().openSession(session.id)
  },

  async refreshRows() {
    const { session } = get()
    if (!session) return
    const summary = await api.session(session.id)
    set({
      rows: summary.rows,
      present: summary.present,
      total: summary.total,
      session: summary.session,
    })
  },

  // ----------------------------------------------------------- listening --
  async startListening() {
    const { session } = get()
    if (!session) {
      set({ error: 'Start a session before listening.' })
      return
    }
    if (get().listening) return

    if (!AudioCapture.supported()) {
      set({
        error:
          'This browser cannot capture audio. Use manual entry, or open the app in Chrome or Safari.',
      })
      return
    }

    set({ connection: 'connecting', error: null })

    const protocol = location.protocol === 'https:' ? 'wss' : 'ws'
    socket = new WebSocket(
      `${protocol}://${location.host}/ws/listen?session_id=${session.id}`,
    )
    socket.binaryType = 'arraybuffer'

    socket.onopen = () => set({ connection: 'open' })
    socket.onerror = () =>
      set({ connection: 'error', error: 'Lost the connection to the recogniser.' })
    socket.onclose = () => set({ connection: 'closed', listening: false })
    socket.onmessage = (event) => handleServerEvent(JSON.parse(event.data), set, get)

    capture = new AudioCapture(16000)
    try {
      await capture.start(get().deviceId, {
        onAudio: (pcm) => {
          if (socket?.readyState === WebSocket.OPEN) socket.send(pcm)
        },
        onPeak: (peak) => set({ peak }),
        onError: (message) => set({ error: message }),
      })
    } catch {
      set({ listening: false, connection: 'closed' })
      socket?.close()
      return
    }

    set({ listening: true, devices: await AudioCapture.devices() })
  },

  async stopListening() {
    if (socket?.readyState === WebSocket.OPEN) {
      socket.send(JSON.stringify({ action: 'stop' }))
    }
    await capture?.stop()
    capture = null
    socket?.close()
    socket = null
    set({ listening: false, connection: 'closed', partial: '', peak: 0, levelDb: -120 })
  },

  async toggleListening() {
    if (get().listening) await get().stopListening()
    else await get().startListening()
  },

  // --------------------------------------------------- human in the loop --
  async confirmPending() {
    const { pending, session } = get()
    if (!pending?.candidate || !session) return
    await api.confirm({
      session_id: session.id,
      roll_number: pending.candidate.roll_number,
      raw_transcript: pending.transcript,
      normalized: pending.normalized,
      confidence: pending.confidence,
    })
    highlight(pending.candidate.roll_number, set)
    set({ pending: null, notice: `Marked ${pending.candidate.roll_number}` })
    await get().refreshRows()
  },

  rejectPending() {
    set({ pending: null, current: null, notice: 'Discarded' })
  },

  async correctPending(roll) {
    const { pending, session } = get()
    if (!session) return
    const clean = roll.trim().toUpperCase()
    try {
      await api.confirm({
        session_id: session.id,
        roll_number: clean,
        raw_transcript: pending?.transcript ?? null,
        normalized: pending?.normalized ?? null,
        confidence: pending?.confidence ?? null,
        corrected_from: pending?.candidate?.roll_number ?? null,
      })
      highlight(clean, set)
      set({ pending: null, notice: `Corrected to ${clean}` })
      await get().refreshRows()
    } catch (error) {
      set({ error: (error as Error).message })
    }
  },

  async markManual(roll) {
    const { session } = get()
    if (!session) return
    const clean = roll.trim().toUpperCase()
    try {
      const result = await api.manualMark(session.id, clean)
      highlight(clean, set)
      set({
        notice: result.already_present
          ? `${clean} was already present`
          : `Marked ${clean}`,
        pending: null,
      })
      await get().refreshRows()
    } catch (error) {
      set({ error: (error as Error).message })
    }
  },

  async undoLast() {
    const { session } = get()
    if (!session) return
    const result = await api.undo(session.id)
    set({
      notice: result.ok ? `Undid ${result.roll_number}` : (result.reason ?? 'Nothing to undo'),
    })
    if (result.ok && result.roll_number) highlight(result.roll_number, set)
    await get().refreshRows()
  },

  async unmark(roll) {
    const { session } = get()
    if (!session) return
    await api.unmark(session.id, roll)
    set({ notice: `Unmarked ${roll}` })
    await get().refreshRows()
  },

  async resetSession() {
    const { session } = get()
    if (!session) return
    const result = await api.resetSession(session.id)
    set({ notice: `Cleared ${result.cleared} student(s)`, current: null, pending: null })
    await get().refreshRows()
  },

  async reprocessLast() {
    const { history, session } = get()
    const last = history[0]
    if (!last || !session) {
      set({ notice: 'Nothing to reprocess' })
      return
    }
    const result = await api.recognizeText(last.result.transcript, session.id, false)
    set({ current: result, pending: needsUser(result) ? result : null })
  },

  // ------------------------------------------------------------- devices --
  async setDevice(deviceId) {
    const wasListening = get().listening
    if (wasListening) await get().stopListening()
    set({ deviceId })
    if (wasListening) await get().startListening()
  },

  async refreshDevices() {
    set({ devices: await AudioCapture.devices() })
  },

  async updateSettings(patch) {
    const response = await api.patchSettings(patch)
    set({ settings: response.settings })
    // Endpointing runs server-side; push the new values to the live socket.
    if (socket?.readyState === WebSocket.OPEN) {
      socket.send(JSON.stringify({ action: 'configure', ...patch }))
    }
  },

  setDebugOpen: (debugOpen) => set({ debugOpen }),
  clearError: () => set({ error: null }),
  setNotice: (notice) => set({ notice }),
}))

// ------------------------------------------------------------- helpers -----
function needsUser(result: RecognitionResult): boolean {
  return result.decision === 'needs_confirmation' || result.decision === 'ambiguous'
}

function highlight(roll: string, set: (partial: Partial<State>) => void) {
  set({ highlighted: roll })
  if (highlightTimer) window.clearTimeout(highlightTimer)
  highlightTimer = window.setTimeout(() => set({ highlighted: null }), 2200)
}

function handleServerEvent(
  event: ServerEvent,
  set: (partial: Partial<State>) => void,
  get: () => State,
): void {
  switch (event.type) {
    case 'level':
      set({ levelDb: event.db, noiseFloorDb: event.noise_floor_db, speaking: event.speech })
      break

    case 'speech_start':
      set({ partial: '', speaking: true })
      break

    case 'partial':
      set({ partial: event.transcript })
      break

    case 'recognition': {
      const result = event.result
      set({
        current: result,
        partial: '',
        pending: needsUser(result) ? result : null,
        history: [{ result, at: Date.now() }, ...get().history].slice(0, 50),
      })
      if (result.candidate && result.decision !== 'empty') {
        highlight(result.candidate.roll_number, set)
      }
      if (result.marked || result.already_present) {
        void get().refreshRows()
      }
      break
    }

    case 'listening':
      set({ listening: event.listening })
      break

    case 'error':
      set({ error: event.message })
      break

    default:
      break
  }
}
