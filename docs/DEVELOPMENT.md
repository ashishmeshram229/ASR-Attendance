# Development

## Setup

```bash
./setup.sh
./run.sh --dev     # backend on :8420, hot-reloading frontend on :5173
```

Open <http://localhost:5173> in dev mode; Vite proxies `/api` and `/ws` to the
backend. In production the backend serves the built bundle from one origin, so
there is no CORS configuration to get wrong.

## Layout

```
backend/app/
  config.py            all tunables; env vars prefixed VA_
  main.py              FastAPI app, lifespan, SPA mount
  api/
    deps.py            AppContext — the whole wiring, in one readable place
    routes.py          REST
    audio_ws.py        /ws/listen — PCM in, recognition events out
    calibration.py     calibration + base-vs-personalised evaluation
  asr/
    base.py            ASREngine interface, Transcription, model catalogue
    engines.py         MLX / faster-whisper / mock
    registry.py        engine selection and lifecycle
    vad.py             endpointing
    prompt.py          roster-derived decoder biasing
  matching/
    lattice.py         CharDist / Lattice primitives
    vocab.py           spoken-token vocabulary (data only)
    normalize.py       transcript → lattice
    profile.py         positional prior learned from the roster
    confusion.py       P(heard | true), seeded + learned
    distance.py        confusion-weighted edit distance
    matcher.py         roster scoring, fit / posterior / confidence
    decision.py        the safety policy
  services/            roster, sessions, recognition orchestration, export
  database/            schema.sql + repositories
frontend/src/
  store.ts             all app logic (zustand) — components stay presentational
  services/api.ts      typed HTTP client
  services/audio.ts    AudioWorklet capture + resampling
  components/          UI
  pages/               screens
```

Two rules the layout enforces:

- **No business logic in React components.** It lives in `store.ts`.
- **No monolithic Python module.** Each matching stage is separately testable,
  which is what makes the evaluation harness meaningful.

## Testing

```bash
./run.sh --test                      # 116 tests, ~2 s
./run.sh --test -- -k matching       # a subset
./run.sh --test -- -x --tb=short     # stop at the first failure
```

| File | Covers |
|---|---|
| `test_normalize.py` | spoken forms → lattice; homophones, NATO, number phrases, filler |
| `test_matching.py` | roster matching, confidence calibration, safety policy, confusion learning |
| `test_attendance.py` | duplicates, undo semantics, provenance, event-log integrity |
| `test_roster.py` | CSV/TSV/XLSX import, header detection, validation errors |
| `test_end_to_end.py` | full pipeline via the mock engine, export, VAD |
| `test_websocket.py` | the live audio path with real PCM frames, and that transcription never blocks audio intake |
| `test_api.py` | HTTP surface |

`MockEngine` replays scripted transcripts through the real pipeline, so the
end-to-end tests need no microphone and no model, and remain deterministic.

### Testing notes worth knowing

`MockEngine.warmup()` is a deliberate no-op. The base class runs a throwaway
inference to pay one-off model-loading costs; a mock has none, and letting it run
would silently consume a scripted transcript before the test sends any audio.

The WebSocket tests drive the **real** endpointer with synthesised PCM. They are
the only tests that exercise the JSON serialisation boundary, and they have
already caught a `numpy.bool_` leak that would have broken the live level meter
in production.

## Evaluation

```bash
./run.sh --eval                       # matching pipeline
./run.sh --eval -- --sweep            # threshold sweep
./run.sh --eval -- --error-rate 0.12  # harsher ASR
./run.sh --benchmark                  # ASR latency on this machine
```

The evaluation injects ASR-style character slips using a table **independent of**
the system's own confusion priors — using the same table would make the
evaluation circular and flattering.

It also corrupts the *identifier* and then renders it into a spoken style, rather
than corrupting rendered text. Corrupting rendered text mangles the insides of
words like "delta", which is not a failure mode any real ASR has, and measures
the wrong thing. (This was a real bug in the harness; it understated accuracy by
15 points.)

Read the sweep table by picking the highest auto-accept rate whose false-accept
rate you can live with — **not** the highest accuracy.

## Adding an ASR backend

Implement `ASREngine` (`load`, `transcribe`) in `app/asr/engines.py`, register it
in `app/asr/registry.py`, and add it to `available_engines()`. `transcribe` takes
mono float32 in `[-1, 1]` and returns a `Transcription` with a confidence in
`[0, 1]`; `logprob_to_confidence()` maps Whisper-style average log-probabilities.

Benchmark it against the existing backends before making it a default. The
`auto` resolution order is a reasonable guess, not a measurement.

## Roll-number formats

There is nothing to configure. Lengths and per-position alphabets are both
learned from whatever roster is loaded, per length group, so a cohort mixing 7-
and 8-character roll numbers works out of the box. `VA_ROLL_MIN_LENGTH` and
`VA_ROLL_MAX_LENGTH` (4 and 16) only bound what is plausible enough to import.

If your format has a fixed alphabet per position that the roster does not fully
cover, the prior will be over-tight; lower `MIN_GROUP_FOR_CHAR_CONSTRAINT` in
`profile.py` or add the missing entries to the roster.

## Code style

- Type hints throughout; `from __future__ import annotations` everywhere.
- Comments explain **why**, not what. The interesting comments in this codebase
  are the ones about calibration, the voiced-time gate, and why partials are off.
- Frontend: `npm run lint` type-checks without emitting.

## Things that will bite you

- **Whisper's prompt window is 224 tokens** and overflowing it truncates
  silently. `build_prompt` caps at 700 characters.
- **The engine lock is global.** Anything that transcribes inside a request
  handler blocks other transcriptions. Keep inference in the executor.
- **`normalize()` is not idempotent over already-normalised strings** in one
  respect: a bare `"OH"` typed by a user is two letters, while `"oh"` spoken is
  ambiguous. Typed input goes through `normalize_manual()`, which does no
  phonetic guessing at all. Do not mix them.
- **SQLite writes are serialised by a single connection per thread.** Fine for
  one user; do not add a background writer without revisiting it.
