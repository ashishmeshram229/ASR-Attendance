-- Voice Attendance -- SQLite schema
--
-- Design notes:
--  * Attendance is stored as an append-only event log, not a mutable status
--    column.  "Present" is a projection over events.  This is what makes UNDO
--    trivially correct and gives the full provenance trail section 19 asks for.
--  * Every recognition keeps the raw transcript, the normalised string and the
--    final roll number separately, so a later audit can tell the difference
--    between "the ASR was wrong" and "the matcher was wrong".
--  * No audio path is stored unless the user opted in.

PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS schema_version (
    version     INTEGER NOT NULL
);

-- ---------------------------------------------------------------- roster ----
CREATE TABLE IF NOT EXISTS roster_groups (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT    NOT NULL UNIQUE,
    created_at  TEXT    NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS students (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    roster_group_id INTEGER NOT NULL REFERENCES roster_groups(id) ON DELETE CASCADE,
    roll_number     TEXT    NOT NULL,
    name            TEXT    NOT NULL DEFAULT '',
    active          INTEGER NOT NULL DEFAULT 1,
    created_at      TEXT    NOT NULL DEFAULT (datetime('now')),
    UNIQUE (roster_group_id, roll_number)
);

CREATE INDEX IF NOT EXISTS idx_students_group ON students(roster_group_id);

-- -------------------------------------------------------------- sessions ----
CREATE TABLE IF NOT EXISTS sessions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT    NOT NULL,
    roster_group_id INTEGER NOT NULL REFERENCES roster_groups(id) ON DELETE CASCADE,
    started_at      TEXT    NOT NULL DEFAULT (datetime('now')),
    ended_at        TEXT,
    notes           TEXT    NOT NULL DEFAULT '',
    settings_json   TEXT    NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_sessions_started ON sessions(started_at DESC);

-- ------------------------------------------------------------ attendance ----
-- Append-only event log.  action is one of: mark, unmark.
CREATE TABLE IF NOT EXISTS attendance_events (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id          INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    roll_number         TEXT    NOT NULL,
    action              TEXT    NOT NULL CHECK (action IN ('mark', 'unmark')),
    created_at          TEXT    NOT NULL DEFAULT (datetime('now')),

    -- provenance
    source              TEXT    NOT NULL DEFAULT 'voice'
                        CHECK (source IN ('voice', 'manual', 'import', 'undo', 'bulk')),
    raw_transcript      TEXT,
    normalized          TEXT,
    confidence          REAL,
    margin              REAL,
    decision            TEXT,
    asr_engine          TEXT,
    asr_model           TEXT,
    latency_ms          INTEGER,
    user_confirmed      INTEGER NOT NULL DEFAULT 0,
    was_corrected       INTEGER NOT NULL DEFAULT 0,
    corrected_from      TEXT,
    audio_path          TEXT,
    candidates_json     TEXT
);

CREATE INDEX IF NOT EXISTS idx_events_session ON attendance_events(session_id, id);
CREATE INDEX IF NOT EXISTS idx_events_roll ON attendance_events(session_id, roll_number);

-- --------------------------------------------------------- personalisation --
-- Learned character confusions, accumulated from user corrections.
CREATE TABLE IF NOT EXISTS confusion_counts (
    true_char   TEXT NOT NULL,
    heard_char  TEXT NOT NULL,
    count       REAL NOT NULL DEFAULT 0,
    updated_at  TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (true_char, heard_char)
);

-- Raw record of every correction, kept so personalisation can be re-derived
-- and so the base-vs-personalised evaluation has a held-out set.
CREATE TABLE IF NOT EXISTS corrections (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id      INTEGER REFERENCES sessions(id) ON DELETE SET NULL,
    raw_transcript  TEXT,
    normalized      TEXT    NOT NULL,
    corrected_to    TEXT    NOT NULL,
    confidence      REAL,
    created_at      TEXT    NOT NULL DEFAULT (datetime('now'))
);

-- Voice calibration recordings and their transcriptions.
CREATE TABLE IF NOT EXISTS calibration_samples (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    prompt_text     TEXT    NOT NULL,
    prompt_kind     TEXT    NOT NULL
                    CHECK (prompt_kind IN ('letter', 'digit', 'roll', 'freeform')),
    transcript      TEXT,
    normalized      TEXT,
    audio_path      TEXT,
    duration_ms     INTEGER,
    asr_engine      TEXT,
    asr_model       TEXT,
    created_at      TEXT    NOT NULL DEFAULT (datetime('now'))
);

-- ---------------------------------------------------------- benchmarking ----
CREATE TABLE IF NOT EXISTS benchmark_runs (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    label               TEXT    NOT NULL,
    engine              TEXT,
    model               TEXT,
    personalized        INTEGER NOT NULL DEFAULT 0,
    samples             INTEGER NOT NULL DEFAULT 0,
    exact_accuracy      REAL,
    character_accuracy  REAL,
    auto_accept_rate    REAL,
    auto_accept_accuracy REAL,
    false_accept_rate   REAL,
    correction_rate     REAL,
    mean_latency_ms     REAL,
    p95_latency_ms      REAL,
    details_json        TEXT,
    created_at          TEXT NOT NULL DEFAULT (datetime('now'))
);

-- ------------------------------------------------------------- settings -----
CREATE TABLE IF NOT EXISTS app_settings (
    key         TEXT PRIMARY KEY,
    value       TEXT NOT NULL,
    updated_at  TEXT NOT NULL DEFAULT (datetime('now'))
);
