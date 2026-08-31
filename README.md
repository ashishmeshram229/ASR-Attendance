# Voice Attendance

Take attendance by reading roll numbers aloud. Everything runs on your Mac —
no account, no cloud, no audio leaves the machine.

Built for alphanumeric roll numbers of **any length** (`DA26M304`, `IC45387`) —
the format is learned from your roster, not configured — and optimised for a
MacBook Air M4.

```
┌──────────────────────────────────────────────┐
│ 2026-08-31 DA COURSE              31 / 42    │
├──────────────────────────────────────────────┤
│                 RECOGNISED                   │
│                                              │
│                 DA26M016                     │
│                                              │
│              ✓ MARKED   97%                  │
├──────────────────────────────────────────────┤
│ Roll No     Student              Status      │
│ DA26M014    Priya Nair           ✓ Present   │
│ DA26M015    Rohan Iyer           ✓ Present   │
│ DA26M016    Meera Desai          ✓ Present   │  ← highlighted
│ DA26M017    Kabir Rao            —           │
└──────────────────────────────────────────────┘
```

---

## Install

```bash
chmod +x setup.sh run.sh run.command
./setup.sh
./run.sh
```

Then open <http://localhost:8420>.

`run.command` can be double-clicked from Finder instead; it runs setup on first
use and opens your browser when the server is ready.

**Requirements:** macOS with Python 3.10+ and Node 18+.
If you have neither: `brew install python@3.12 node`.

The first `./setup.sh` takes a few minutes. The speech model (~480 MB) downloads
the first time you listen — run `./run.sh --preload` beforehand to avoid waiting
in front of a class.

---

## Using it

1. **Roster → Import.** Drop in your CSV or XLSX. The importer finds the
   roll-number column by header name (`Roll No.`, `roll_number`, `Registration
   No`, …) and falls back to detecting it by shape. Every rejected row is
   reported with its line number and the reason.

   It also tolerates mislabelled columns. Exports commonly head a column
   "First name" while filling it with the roll number; a name part that *is*
   the roll number is dropped rather than joined, so you get `Chinmay Borker`
   and not `AE23B036 Chinmay Borker`.

   **Mixed roll-number lengths are fine.** Nothing is pinned to 8 characters:
   the app learns which lengths your roster uses and which character shape each
   one has. A cohort with 243 eight-character rolls and one seven-character roll
   imports all 244, and both formats are recognised and typeable.
2. **Sessions → Start.** Name it and go.
3. **Press Space, then read roll numbers aloud.**

Say them however is natural:

| You say | Recognised |
|---|---|
| "DA26M016" | `DA26M016` |
| "D A two six M zero one six" | `DA26M016` |
| "D A twenty six M oh one six" | `DA26M016` |
| "delta alpha two six mike oh one six" | `DA26M016` |
| "dee ay two six em zero one six" | `DA26M016` |

Confident matches are marked instantly. Uncertain ones wait for you.

### Reading continuously

The app is built for reading a register straight through without pausing.
Speech intake and recognition run independently, so you can start the next roll
number while the previous one is still being recognised — audio is never dropped
and the panel shows **Recognising** immediately rather than sitting on the last
answer. If you get ahead of the machine, the queue depth is shown so the backlog
is visible instead of feeling like a freeze.

Everything you mark appears in **Just marked** down the right-hand side, newest
first, with the time and how it was marked. Undone entries stay visible but
crossed out, and each row has its own undo.

### Keyboard

The app is designed to be driven without touching the trackpad.

| Key | Action |
|---|---|
| <kbd>Space</kbd> | Start / pause listening |
| <kbd>Enter</kbd> | Confirm the suggestion |
| <kbd>Esc</kbd> | Reject it |
| <kbd>U</kbd> | Undo the last mark |
| <kbd>M</kbd> | Jump to manual entry |
| <kbd>R</kbd> | Reprocess the last utterance |
| <kbd>D</kbd> | Toggle the debug panel |

### When it is unsure

Uncertain recognitions are **never** marked automatically. You get the roll
number, a confidence figure, the runners-up as one-click buttons, and
<kbd>Enter</kbd> / <kbd>Esc</kbd>. A correction takes about a second, and it
teaches the system: every correction updates a per-character confusion model
that makes the same mistake less likely next time.

Manual entry is always visible. If the microphone or the model fails entirely,
you can still type roll numbers and finish the class.

---

## How it works

The naive design — microphone → speech-to-text → mark attendance — fails in a
classroom, because a general-purpose ASR is solving a much harder problem than
the one you have. You are not transcribing arbitrary English; you are choosing
between about forty known strings.

```
  microphone (browser, 16 kHz mono PCM over a WebSocket)
        ↓
  endpointing            adaptive noise floor + hangover, so the pauses
        ↓                inside "D A … two six … M" don't end the utterance
  Whisper                biased with real roster prefixes as a decoder prompt
        ↓
  normalisation          "oh"→{0, O}, "twenty six"→26, "delta"→D, filler dropped
        ↓                produces a *lattice*, not a guess
  positional prior       learned from your roster: position 5 is always a digit,
        ↓                so "oh" there is 0, full stop
  roster matching        every entry scored with a confusion-weighted likelihood
        ↓
  confidence             gated fit × posterior over the roster
        ↓
  decision               mark · ask · reject   (never guess)
        ↓
  SQLite                 append-only event log with full provenance
```

Two ideas carry most of the weight.

**Ambiguity is preserved, not resolved early.** When the ASR emits "oh", the
normaliser does not pick between the digit `0` and the letter `O`. It records
both with weights and lets the roster decide. Resolving it early is how systems
mark the wrong student.

**Confidence separates two different failures.** A low score can mean "that
wasn't a roll number" or "it was one of these two students" — and those deserve
opposite responses. The matcher reports `fit` (how well the audio explains an
entry) separately from the `posterior` (how far ahead the leader is), so a
mumble gets ignored while a genuine tie gets a prompt.

`docs/ARCHITECTURE.md` has the details.

---

## Measured results

### Matching pipeline

`./run.sh --eval` — 245-student roster, 1,470 spoken utterances across six
speaking styles, plus 60 non-roll utterances, with a 6 % per-character ASR slip
rate injected independently of the system's own confusion priors:

| Metric | Result |
|---|---|
| Exact roll accuracy | **100.0 %** |
| Character accuracy | 98.7 % |
| Auto-accept rate | 99.1 % |
| **False-accept rate** | **0.00 %** |
| Noise correctly rejected | 60 / 60 (100 %) |

Run against the real 244-student roster (mixed 7- and 8-character entries,
43 prefix families) the numbers are the same.

The positional prior does not change accuracy (the roster search would have got
there anyway) — it raises the auto-accept rate from 95.5 % to 99.8 %, i.e. it
removes interruptions rather than errors.

### Real speech, real model

End-to-end through synthesised speech → `faster-whisper small.en` → the full
pipeline: **5 / 5 exact**, duplicate correctly refused, noise correctly
rejected, export verified.

The same test on `tiny.en` got **0 / 4** — it truncated `DA26M001` to `DA26M`.
That is why `small` is the default rather than something faster.

### Latency — what was tried, and what actually helped

Per roll number the delay is: **endpointing wait + inference + matching**.

| Component | Cost | Reducible? |
|---|---|---|
| Endpointing wait | was 920 ms, now **620 ms** | Yes — cut, see below |
| Whisper inference (`small.en`, x86 CPU) | ~3.5 s | Not without losing accuracy |
| Matching + decision | ~12 ms | Already negligible |

**What was cut.** The silence timeout went from 700 ms to 400 ms, removing
300 ms of dead time from every single roll number. The 220 ms hangover still
absorbs the pauses *inside* a spelled identifier, so "D A … two six … M" is
still one utterance — verified.

**What did not help, despite looking promising.** Measured, then rejected:

- *Greedy decoding and dropping timestamps* — saves nothing measurable at
  12 samples and costs accuracy (100 % → 92 %). Beam search stays.
- *A smaller model* — `base.en` and `tiny.en` are 3-5× faster but drop
  characters entirely, and the roster prior cannot rescue a transcript that
  lost half its content: exact accuracy fell to 42 % and 58 %. `distil-small.en`
  was both slower and worse. **`small` is the floor for this task.**
- *Trimming audio to the speech* — Whisper pads every input to a 30-second
  window, so a 1-second clip and a 2-second clip cost the same encoder pass.

**What was fixed instead.** Transcription used to run inline in the WebSocket
receive loop, so the server stopped reading audio for the whole inference — the
level meter froze and audio backed up exactly when reading fastest. Recognition
now runs on a worker behind a queue: intake never stops, utterances are
processed in order, and the queue depth is reported to the UI. Verified with
eight roll numbers pushed back-to-back in 28 ms — all eight recognised, in
order, nothing lost.

That does not make inference faster. If you read faster than the model can
transcribe, a backlog builds and the app tells you so rather than appearing
frozen. The real fix for that is the M4's GPU:

Those CPU figures are a **floor, not a prediction for your machine**. An M4
running `mlx-whisper` on the GPU is substantially faster, and the numbers have
not been measured there — run `./run.sh --benchmark` on your Mac to get real
ones.

---

## Speech models

| Model | Download | RAM | Speed | Accuracy |
|---|---|---|---|---|
| tiny | 75 MB | ~390 MB | Fastest | Too low for roll numbers — measured 0/4 |
| base | 145 MB | ~500 MB | Very fast | Usable, verify first |
| **small** | **484 MB** | **~1 GB** | **Fast** | **Default — measured 5/5** |
| medium | 1.5 GB | ~2.6 GB | Moderate | Very good |
| large-v3-turbo | 1.6 GB | ~3 GB | Moderate | Best |

Change it under **Settings → Speech model**.

### Why this engine

On Apple Silicon the app uses **mlx-whisper**, which runs Whisper on the M4's
GPU through Metal with unified memory. That last part matters more than raw
throughput here: roll numbers are one- to two-second utterances, so fixed
per-call overhead dominates, and MLX has no host-to-device copy to pay on every
utterance. A backend with a better real-time factor on a long podcast is not
automatically better at this.

**faster-whisper** (CTranslate2, int8 on CPU) is the automatic fallback. It is
portable and dependency-light, so it is also the right answer if MLX breaks
after an OS update.

If neither installs, the app still starts and runs in manual-entry mode. A
missing model degrades the app; it never blocks it.

---

## Privacy

- Audio is processed **on your machine**. Nothing is uploaded, ever.
- **Raw audio is not stored** (Settings → Privacy to opt in for debugging).
- Calibration recordings, if you use calibration, live in `data/calibration/`
  and there is a button that deletes them and their database rows together.
- Attendance lives in `data/attendance.db` on your disk.
- After the model download, the app needs no network at all.
- `.gitignore` excludes the database, recordings and any roster you import, so
  student data cannot be committed by accident.

---

## Voice calibration

Optional. Read a short script (A–Z, 0–9, some real roll numbers); each recording
is transcribed once and the difference between what you said and what came back
becomes evidence for the confusion model. Nothing is retrained, which is why it
takes minutes rather than hours.

**Calibration → Run comparison** evaluates base against personalised on samples
the personalised model never learned from, and reports the difference — including
when it is zero or negative. See `docs/VOICE_CALIBRATION.md`.

---

## Exporting

**Export XLSX** or **Export CSV** from the session sidebar.

```csv
roll_number,name,status,timestamp,source,confidence
DA26M001,Priya Nair,Present,10:31:22,voice,0.97
DA26M002,Rohan Iyer,Absent,,,
DA26M003,Meera Desai,Present,10:31:57,manual,
```

The XLSX has a second sheet with the session's quality metrics — mean confidence,
mean latency, correction count — which is how you tell whether your thresholds
are set sensibly.

---

## Troubleshooting

**The microphone does nothing.** macOS asks per browser. Check System Settings →
Privacy & Security → Microphone. The level meter in the sidebar should move when
you speak; if it does not, the browser never got audio.

**It cuts me off mid-roll-number.** Raise *Silence before submitting* (sidebar).
Slow, deliberate spelling needs 900–1200 ms.

**It triggers on room noise.** Lower *Microphone sensitivity*, or raise the
*Noise gate*. The amber line on the level meter is the estimated noise floor;
speech should clearly cross it.

**It asks me to confirm too often.** Lower the automatic threshold in Settings —
but run `./run.sh --eval --sweep` first and look at what it does to the
false-accept rate. That column is the one that matters.

**It marked the wrong student.** That should not happen; please raise the
automatic threshold and check the debug panel (<kbd>D</kbd>) for what the ASR
actually produced. Undo with <kbd>U</kbd>.

**Recognition is slow.** Try `base` in Settings, and `./run.sh --benchmark` to
see real numbers for your machine.

**Nothing works at all.** Manual entry (<kbd>M</kbd>) needs no microphone and no
model. You can finish the class and debug afterwards.

---

## Development

```bash
./run.sh --dev          # backend + hot-reloading frontend on :5173
./run.sh --test         # 116 tests
./run.sh --eval         # matching evaluation
./run.sh --eval --sweep # threshold sweep
./run.sh --benchmark    # ASR latency on this machine
```

Layout:

```
backend/app/
  matching/     normalisation, confusion model, roster matching, decisions
  asr/          engine adapters (MLX / faster-whisper / mock), endpointing
  services/     roster, sessions, recognition orchestration, export
  database/     schema and repositories
  api/          REST + WebSocket
frontend/src/   React + TypeScript + Tailwind
scripts/        evaluation, benchmarking, roster tools
docs/           architecture, calibration, development
```

See `docs/DEVELOPMENT.md`.

---

## Known limitations

- **Latency has not been measured on an M4.** The figures above are from an x86
  CI container. Run `./run.sh --benchmark` on your Mac.
- **Recognition accuracy was validated with synthesised speech**, not a human
  voice in a noisy room. The matching layer is measured thoroughly on 1,470
  synthetic utterances; the acoustic layer is only sanity-checked.
- **Personalisation is unproven on real data.** The machinery and the honest
  evaluation are both there; whether it helps *you* is a question the
  Calibration page answers after you have recorded some samples.
- **Latency is dominated by Whisper's fixed encoder pass** and cannot be
  reduced further without losing accuracy — see the latency section. Reading
  faster than the model transcribes builds a visible backlog.
- **English only** by default (`VA_ASR_LANGUAGE`).
- **The endpointer is energy-based.** It is well suited to a close microphone;
  a lectern mic across a loud room would want a neural VAD.
- **No speaker identification.** Anyone near the microphone can mark attendance.

## Possible next steps

- Measure on the M4 and set the default model from data rather than inference.
- Constrained decoding — restricting the decoder to roster-reachable token
  sequences would beat prompt biasing, at the cost of a custom decode loop.
- Batch mode: read a whole column of roll numbers in one breath and segment
  afterwards.
- A confusion model conditioned on position, not just character identity; the
  data to fit it is already being collected.
# ASR-Attendance
