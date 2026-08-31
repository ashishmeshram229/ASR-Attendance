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

/** One line in the visible history strip. */
export interface HistoryEntry {
  id: string
  rollNumber: string
  name: string | null
  at: number
  confidence: number
  source: 'voice' | 'manual' | 'confirmed' | 'corrected'
  transcript: string
  /** Set once the entry has been undone, so the row can grey out in place. */
  undone?: boolean
  latencyMs?: number | null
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
  /** Roll-number lengths this roster uses, learned from it rather than set. */
  rollLengths: number[]

  // -- live recognition
  listening: boolean
  connection: ConnectionState
  partial: string
  current: RecognitionResult | null
  /** Set when the user must confirm, reject or correct before anything is marked. */
  pending: RecognitionResult | null
  highlighted: string | null
  /** Recently marked students, newest first — the visible register tape. */
  history: HistoryEntry[]
  /** Every recognition, marked or not, for the debug panel. */
  recognitions: RecognitionResult[]
  /** True between end-of-speech and the answer arriving. */
  processing: boolean
  /** Utterances waiting behind the one being transcribed. */
  queued: number
  /** End-of-speech to answer for the last utterance, in ms. */
  lastLatencyMs: number | null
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
  loadHistory: () => Promise<void>
  undoEntry: (rollNumber: string) => Promise<void>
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
  rollLengths: [],

  listening: false,
  connection: 'idle',
  partial: '',
  current: null,
  pending: null,
  highlighted: null,
  history: [],
  recognitions: [],
  processing: false,
  queued: 0,
  lastLatencyMs: null,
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
      const profile = await api.rosterProfile(summary.session.roster_group_id)
      set({
        rollLengths: profile.lengths,
        session: summary.session,
        rows: summary.rows,
        present: summary.present,
        total: summary.total,
        current: null,
        pending: null,
        highlighted: null,
        history: [],
        recognitions: [],
      })
      socket?.send(JSON.stringify({ action: 'session', session_id: id }))
      await get().loadHistory()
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

  /** Rebuild the history strip from the event log, which is the real record. */
  async loadHistory() {
    const { session } = get()
    if (!session) return
    const events = await api.events(session.id, 100)

    // The log is append-only: an "unmark" cancels the most recent live "mark"
    // for that roll number. Fold oldest-first so the projection is correct.
    const undone = new Set<number>()
    const ordered = [...events].sort((a, b) => a.id - b.id)
    for (const event of ordered) {
      if (event.action !== 'unmark') continue
      for (let i = ordered.length - 1; i >= 0; i--) {
        const candidate = ordered[i]
        if (
          candidate.action === 'mark' &&
          candidate.roll_number === event.roll_number &&
          candidate.id < event.id &&
          !undone.has(candidate.id)
        ) {
          undone.add(candidate.id)
          break
        }
      }
    }

    const names = new Map(get().rows.map((r) => [r.roll_number, r.name]))
    const history: HistoryEntry[] = ordered
      .filter((e) => e.action === 'mark')
      .reverse()
      .map((e) => ({
        id: `e${e.id}`,
        rollNumber: e.roll_number,
        name: names.get(e.roll_number) ?? null,
        at: Date.parse(`${e.created_at}Z`) || Date.now(),
        confidence: e.confidence ?? 1,
        source: e.was_corrected
          ? 'corrected'
          : e.source === 'manual'
            ? 'manual'
            : e.user_confirmed
              ? 'confirmed'
              : 'voice',
        transcript: e.raw_transcript ?? '',
        undone: undone.has(e.id),
        latencyMs: e.latency_ms,
      }))
    set({ history })
  },

  async undoEntry(rollNumber) {
    const { session } = get()
    if (!session) return
    await api.unmark(session.id, rollNumber)
    set({ notice: `Unmarked ${rollNumber}` })
    await get().refreshRows()
    await get().loadHistory()
  },

  async stopListening() {
    if (socket?.readyState === WebSocket.OPEN) {
      socket.send(JSON.stringify({ action: 'stop' }))
    }
    await capture?.stop()
    capture = null
    socket?.close()
    socket = null
    set({
      listening: false,
      connection: 'closed',
      partial: '',
      peak: 0,
      levelDb: -120,
      processing: false,
      queued: 0,
    })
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
    set({
      pending: null,
      notice: `Marked ${pending.candidate.roll_number}`,
      history: [
        entry(pending.candidate.roll_number, pending.candidate.name, 'confirmed',
              pending.confidence, pending.transcript),
        ...get().history,
      ].slice(0, 100),
    })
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
      set({
        pending: null,
        notice: `Corrected to ${clean}`,
        history: [
          entry(clean, null, 'corrected', pending?.confidence ?? 1,
                pending?.transcript ?? ''),
          ...get().history,
        ].slice(0, 100),
      })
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
        history: result.already_present
          ? get().history
          : [entry(clean, null, 'manual', 1, ''), ...get().history].slice(0, 100),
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
    if (result.ok && result.roll_number) {
      highlight(result.roll_number, set)
      // Grey the row out in place rather than removing it: seeing what was
      // undone is more useful than a row silently vanishing.
      const undoneRoll = result.roll_number
      let marked = false
      set({
        history: get().history.map((h) => {
          if (!marked && h.rollNumber === undoneRoll && !h.undone) {
            marked = true
            return { ...h, undone: true }
          }
          return h
        }),
      })
    }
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
    const { recognitions, session } = get()
    const last = recognitions[0]
    if (!last || !session) {
      set({ notice: 'Nothing to reprocess' })
      return
    }
    const result = await api.recognizeText(last.transcript, session.id, false)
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
function entry(
  rollNumber: string,
  name: string | null,
  source: HistoryEntry['source'],
  confidence: number,
  transcript: string,
): HistoryEntry {
  return {
    id: `${source}-${rollNumber}-${Date.now()}`,
    rollNumber,
    name,
    at: Date.now(),
    confidence,
    source,
    transcript,
  }
}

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

    // Sent the moment an utterance leaves the endpointer for the recogniser.
    // Showing it immediately is what makes continuous reading feel responsive:
    // the user gets confirmation that the utterance landed without waiting for
    // the model.
    case 'processing':
      set({ processing: true, queued: event.queued })
      break

    case 'backlog':
      set({ queued: event.queued })
      break

    case 'partial':
      set({ partial: event.transcript })
      break

    case 'recognition': {
      const result = event.result
      set({
        current: result,
        partial: '',
        processing: false,
        queued: event.queued ?? 0,
        lastLatencyMs: event.total_latency_ms ?? result.latency_ms ?? null,
        pending: needsUser(result) ? result : null,
        recognitions: [result, ...get().recognitions].slice(0, 50),
      })

      if (result.candidate && result.decision !== 'empty') {
        highlight(result.candidate.roll_number, set)
      }

      // Marked automatically: add to the visible history immediately rather
      // than waiting for the roster refresh, so the tape keeps up with speech.
      if (result.marked && result.candidate) {
        const marked: HistoryEntry = {
          id: result.recognition_id,
          rollNumber: result.candidate.roll_number,
          name: result.candidate.name,
          at: Date.now(),
          confidence: result.confidence,
          source: 'voice',
          transcript: result.transcript,
          latencyMs: event.total_latency_ms ?? result.latency_ms,
        }
        set({ history: [marked, ...get().history].slice(0, 100) })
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
