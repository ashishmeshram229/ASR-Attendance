/**
 * Types mirroring the backend's pydantic models.
 *
 * Kept hand-written rather than generated: the surface is small, and a
 * hand-written file is where the *meaning* of each decision state can be
 * documented for whoever writes the UI next.
 */

/** What the system proposes to do with a recognition. */
export type Decision =
  | 'auto_confirmed'      // marked without asking
  | 'needs_confirmation'  // confident, but below the automatic threshold
  | 'ambiguous'           // two students fit equally well
  | 'already_present'     // duplicate; nothing to do
  | 'no_match'            // nothing on the roster fits
  | 'invalid_format'      // wrong number of characters
  | 'empty'               // nothing intelligible was heard

export type AttendanceStatus = 'present' | 'absent'
export type RecognitionSource = 'voice' | 'manual' | 'import' | 'undo' | 'bulk'

export interface Candidate {
  roll_number: string
  name: string | null
  fit: number
  posterior: number
  confidence: number
  mismatches: number[]
}

export interface RecognitionResult {
  recognition_id: string
  transcript: string
  normalized: string
  decision: Decision
  reason: string
  confidence: number
  margin: number
  evidence: number
  candidate: Candidate | null
  alternatives: Candidate[]
  marked: boolean
  already_present: boolean
  lattice: Record<string, number>[]
  unknown_tokens: string[]
  dropped_tokens: string[]
  latency_ms: number | null
  asr_engine: string | null
  asr_model: string | null
  partial: boolean
}

export interface RosterRow {
  roll_number: string
  name: string
  status: AttendanceStatus
  marked_at: string | null
  source: RecognitionSource | null
  confidence: number | null
  was_corrected: boolean
}

export interface Student {
  id: number | null
  roll_number: string
  name: string
  active: boolean
}

export interface RosterGroup {
  id: number
  name: string
  student_count: number
  created_at: string | null
}

export interface AttendanceSession {
  id: number
  name: string
  roster_group_id: number
  started_at: string | null
  ended_at: string | null
  notes: string
  present_count: number
  total_count: number
}

export interface SessionSummary {
  session: AttendanceSession
  rows: RosterRow[]
  present: number
  absent: number
  total: number
  corrections: number
  mean_confidence: number | null
  mean_latency_ms: number | null
}

export interface RosterImportError {
  line: number
  value: string
  reason: string
}

export interface RosterImportResult {
  roster_group_id: number | null
  group_name: string
  imported: number
  skipped: number
  errors: RosterImportError[]
  duplicates: string[]
}

export interface AppSettings {
  auto_confirm_threshold: number
  confirm_threshold: number
  min_margin: number
  auto_confirm_enabled: boolean
  silence_timeout_ms: number
  min_utterance_ms: number
  max_utterance_ms: number
  vad_threshold_db: number
  vad_sensitivity: number
  partial_results: boolean
  store_raw_audio: boolean
  personalization_enabled: boolean
  asr_model_size: string
  asr_engine: string
  roll_min_length: number
  roll_max_length: number
}

export interface AsrStatus {
  engine: string
  model: string
  model_size: string
  loaded: boolean
  error: string | null
  available: Record<string, boolean>
  platform: {
    system: string
    machine: string
    chip: string
    python: string
    apple_silicon: boolean
  }
  acceleration: string
}

export interface ModelOption {
  size: string
  label: string
  download_mb: number
  ram_mb: number
  speed: string
  accuracy: string
  recommended: boolean
}

export interface SystemInfo {
  platform: AsrStatus['platform']
  asr: AsrStatus
  models: ModelOption[]
  settings: AppSettings
  privacy: {
    store_raw_audio: boolean
    audio_dir: string
    calibration_dir: string
    database: string
    network_calls: string
  }
}

export interface PositionInfo {
  index: number
  class: 'D' | 'L' | 'M'
  alphabet: string
  distinct: number
}

export interface LengthGroupInfo {
  length: number
  size: number
  pattern: string
  positions: PositionInfo[]
}

/** Rosters mix formats, so the profile is a family of per-length groups. */
export interface RosterProfileInfo {
  size: number
  lengths: number[]
  dominant_length: number | null
  pattern: string
  groups: LengthGroupInfo[]
  /** The dominant group, flattened — what the UI shows by default. */
  length: number | null
  positions: PositionInfo[]
}

export interface AttendanceEvent {
  id: number
  session_id: number
  roll_number: string
  action: 'mark' | 'unmark'
  created_at: string
  source: string
  raw_transcript: string | null
  normalized: string | null
  confidence: number | null
  decision: string | null
  latency_ms: number | null
  user_confirmed: boolean
  was_corrected: boolean
  corrected_from: string | null
}

export interface CalibrationPrompt {
  kind: 'letter' | 'digit' | 'roll' | 'freeform'
  text: string
  index: number
  total: number
}

export interface EvaluationMetrics {
  label: string
  samples: number
  exact_accuracy: number
  character_accuracy: number
  auto_accept_rate: number
  auto_accept_accuracy: number
  false_accept_rate: number
  correction_rate: number
  mean_latency_ms: number | null
  p95_latency_ms: number | null
  details: Record<string, unknown>
}

/** WebSocket events sent by the server. */
export type ServerEvent =
  | { type: 'ready'; asr: AsrStatus; prompt_active: boolean; sample_rate: number }
  | { type: 'level'; db: number; noise_floor_db: number; speech: boolean }
  | { type: 'speech_start' }
  | { type: 'processing'; duration_ms: number; queued: number }
  | { type: 'backlog'; queued: number }
  | { type: 'partial'; transcript: string; duration_ms: number }
  | {
      type: 'recognition'
      result: RecognitionResult
      audio_duration_ms?: number
      asr_latency_ms?: number
      /** End of speech to answer — the delay the user actually feels. */
      total_latency_ms?: number
      queued?: number
    }
  | { type: 'listening'; listening: boolean }
  | { type: 'configured' }
  | { type: 'session'; session_id: number | null }
  | { type: 'error'; code: string; message: string; detail?: string; transcript?: string }
