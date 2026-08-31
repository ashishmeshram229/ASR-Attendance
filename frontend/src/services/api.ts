/** Typed HTTP client. All business logic stays out of components. */

import type {
  AppSettings,
  AttendanceEvent,
  AttendanceSession,
  CalibrationPrompt,
  EvaluationMetrics,
  RosterGroup,
  RosterImportResult,
  RosterProfileInfo,
  RecognitionResult,
  RosterRow,
  SessionSummary,
  Student,
  SystemInfo,
} from '@/types'

const BASE = '/api'

export class ApiError extends Error {
  constructor(message: string, readonly status: number) {
    super(message)
    this.name = 'ApiError'
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${BASE}${path}`, {
    headers: init?.body instanceof FormData
      ? undefined
      : { 'Content-Type': 'application/json' },
    ...init,
  })
  if (!response.ok) {
    let detail = response.statusText
    try {
      const body = await response.json()
      detail = body.detail ?? detail
    } catch {
      /* response had no JSON body */
    }
    throw new ApiError(detail, response.status)
  }
  if (response.status === 204) return undefined as T
  return (await response.json()) as T
}

export const api = {
  // -- system ---------------------------------------------------------------
  health: () => request<{ status: string }>('/health'),
  systemInfo: () => request<SystemInfo>('/system/info'),
  getSettings: () => request<AppSettings>('/settings'),
  patchSettings: (patch: Partial<AppSettings>) =>
    request<{ applied: Partial<AppSettings>; settings: AppSettings }>('/settings', {
      method: 'PATCH',
      body: JSON.stringify(patch),
    }),
  loadEngine: (engine?: string) =>
    request<{ ok: boolean }>(`/asr/load${engine ? `?engine=${engine}` : ''}`, {
      method: 'POST',
    }),

  // -- roster ---------------------------------------------------------------
  groups: () => request<RosterGroup[]>('/roster/groups'),
  importRoster: (file: File, name?: string, replace = false) => {
    const form = new FormData()
    form.append('file', file)
    const params = new URLSearchParams()
    if (name) params.set('name', name)
    if (replace) params.set('replace', 'true')
    return request<RosterImportResult>(`/roster/import?${params}`, {
      method: 'POST',
      body: form,
    })
  },
  students: (groupId: number) => request<Student[]>(`/roster/${groupId}/students`),
  rosterProfile: (groupId: number) =>
    request<RosterProfileInfo>(`/roster/${groupId}/profile`),
  rosterLengths: async (groupId: number): Promise<number[]> =>
    (await request<RosterProfileInfo>(`/roster/${groupId}/profile`)).lengths,
  addStudent: (groupId: number, roll_number: string, name: string) =>
    request<Student>(`/roster/${groupId}/students`, {
      method: 'POST',
      body: JSON.stringify({ roll_number, name }),
    }),
  updateStudent: (studentId: number, patch: Partial<Student>) =>
    request<{ ok: boolean }>(`/roster/students/${studentId}`, {
      method: 'PATCH',
      body: JSON.stringify(patch),
    }),
  deleteStudent: (studentId: number) =>
    request<{ ok: boolean }>(`/roster/students/${studentId}`, { method: 'DELETE' }),
  deleteGroup: (groupId: number) =>
    request<{ ok: boolean }>(`/roster/groups/${groupId}`, { method: 'DELETE' }),

  // -- sessions -------------------------------------------------------------
  sessions: () => request<AttendanceSession[]>('/sessions'),
  createSession: (name: string, roster_group_id: number, notes = '') =>
    request<AttendanceSession>('/sessions', {
      method: 'POST',
      body: JSON.stringify({ name, roster_group_id, notes }),
    }),
  session: (id: number) => request<SessionSummary>(`/sessions/${id}`),
  rows: (id: number) => request<RosterRow[]>(`/sessions/${id}/rows`),
  events: (id: number, limit = 200) =>
    request<AttendanceEvent[]>(`/sessions/${id}/events?limit=${limit}`),
  endSession: (id: number) => request<{ ok: boolean }>(`/sessions/${id}/end`, { method: 'POST' }),
  resetSession: (id: number) =>
    request<{ ok: boolean; cleared: number }>(`/sessions/${id}/reset`, { method: 'POST' }),
  deleteSession: (id: number) =>
    request<{ ok: boolean }>(`/sessions/${id}`, { method: 'DELETE' }),
  exportUrl: (id: number, fmt: 'csv' | 'xlsx') =>
    `${BASE}/sessions/${id}/export?fmt=${fmt}`,

  // -- recognition ----------------------------------------------------------
  recognizeText: (transcript: string, session_id?: number, apply = true) =>
    request<RecognitionResult>('/recognize/text', {
      method: 'POST',
      body: JSON.stringify({ transcript, session_id, apply }),
    }),
  confirm: (payload: {
    session_id: number
    roll_number: string
    raw_transcript?: string | null
    normalized?: string | null
    confidence?: number | null
    corrected_from?: string | null
  }) =>
    request<{ marked: boolean; already_present: boolean; roll_number: string }>(
      '/attendance/confirm',
      { method: 'POST', body: JSON.stringify(payload) },
    ),
  manualMark: (session_id: number, roll_number: string, corrected_from?: string) =>
    request<{ marked: boolean; already_present: boolean; roll_number: string }>(
      '/attendance/manual',
      { method: 'POST', body: JSON.stringify({ session_id, roll_number, corrected_from }) },
    ),
  undo: (session_id: number) =>
    request<{ ok: boolean; roll_number?: string; reason?: string }>(
      `/attendance/undo?session_id=${session_id}`,
      { method: 'POST' },
    ),
  unmark: (session_id: number, roll_number: string) =>
    request<{ ok: boolean }>(
      `/attendance/unmark?session_id=${session_id}&roll_number=${roll_number}`,
      { method: 'POST' },
    ),

  // -- personalisation ------------------------------------------------------
  personalizationStatus: () =>
    request<{
      enabled: boolean
      corrections: number
      calibration_samples: number
      learned_confusions: {
        true_char: string
        heard_char: string
        count: number
        prior: number
        posterior: number
      }[]
    }>('/personalization/status'),
  clearPersonalization: () =>
    request<{ ok: boolean }>('/personalization', { method: 'DELETE' }),

  // -- calibration ----------------------------------------------------------
  calibrationPrompts: (groupId?: number) =>
    request<CalibrationPrompt[]>(
      `/calibration/prompts${groupId ? `?group_id=${groupId}` : ''}`,
    ),
  submitCalibration: (promptText: string, promptKind: string, audio: Blob) => {
    const form = new FormData()
    form.append('prompt_text', promptText)
    form.append('prompt_kind', promptKind)
    form.append('audio', audio, 'sample.wav')
    return request<{
      transcript: string
      normalized: string
      expected: string
      correct: boolean
      aligned: boolean
      confusions_learned: number
      latency_ms: number
    }>('/calibration/sample', { method: 'POST', body: form })
  },
  clearCalibration: () =>
    request<{ ok: boolean; audio_files_removed: number }>('/calibration/samples', {
      method: 'DELETE',
    }),
  evaluateCalibration: (groupId: number) =>
    request<EvaluationMetrics[]>(`/calibration/evaluate?group_id=${groupId}`, {
      method: 'POST',
    }),
}
