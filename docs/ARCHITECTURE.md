# Architecture

## The problem, stated precisely

Given an utterance, decide which of ~40–250 known alphanumeric identifiers the
speaker meant — or decide that they did not mean any of them. Their length and
character shape are learned from the roster, not assumed.

That framing matters. It is a **constrained classification** problem, not a
transcription problem, and almost every design choice below follows from
refusing to treat it as the latter.

Two error types, with very different costs:

| Error | Cost |
|---|---|
| Marking the **wrong** student | A student is recorded absent while present, and nobody notices until the term ends. |
| Marking **nobody** | The teacher says it again, or types it. Two seconds. |

The second is roughly a hundred times cheaper. Every threshold in this system is
set accordingly, and `false_accept_rate` is the metric that gates changes.

---

## Pipeline

```
browser microphone
    │  16 kHz mono PCM, 64 ms frames, over a WebSocket
    ▼
VoiceActivityDetector            app/asr/vad.py
    │  adaptive noise floor, 220 ms hangover, 300 ms pre-roll
    ▼  one contiguous utterance
ASREngine                        app/asr/engines.py
    │  Whisper, biased with roster prefixes  (app/asr/prompt.py)
    ▼  transcript + acoustic confidence
normalize()                      app/matching/normalize.py
    │  spoken tokens → character lattice
    ▼
RosterProfile.constrain()        app/matching/profile.py
    │  positional prior learned from the roster
    ▼
match()                          app/matching/matcher.py
    │  confusion-weighted likelihood per roster entry
    ▼  ranked candidates with fit / posterior / confidence
decide()                         app/matching/decision.py
    │  safety policy
    ▼
AttendanceRepo.append()          app/database/repo.py
       append-only event log
```

---

## The lattice

The central data structure. Rather than collapsing a transcript into one guessed
string, the normaliser emits a probability distribution per character position.

`"D A two six M oh one two"` becomes:

```
[{D:1.0}, {A:1.0}, {2:1.0}, {6:1.0}, {M:1.0}, {0:0.62, O:0.38}, {1:1.0}, {2:1.0}]
```

Position 5 is genuinely ambiguous and the lattice says so. A system that picks
`0` there because it is more common is guessing; a system that picks `O` because
it appeared first is guessing differently. Both eventually mark the wrong
student. Carrying the ambiguity forward costs nothing and lets a component with
more information — the roster — resolve it.

The normaliser also handles a subtler ambiguity: **length**. The ASR token `"ee"`
is either the single letter `E` spelled aloud, or the two letters `EE` of a
roster prefix like `EE25S083`. Deciding per token is impossible. Deciding
against the known identifier length is trivial, so `_select_segments` keeps both
readings and picks the combination that yields a well-formed roll number.

---

## The positional prior

Real roll numbers are not arbitrary strings. In the roster this was built
against, 243 of 244 entries match `LLDDLDDD`, and each position draws from a
small alphabet:

```
position 0  letter  ABCDEGHIMNOP
position 2  digit   24
position 5  digit   01234689
```

`RosterProfile` learns this from whatever roster is loaded — it is never
hard-coded, and a roster with no consistent shape simply produces a permissive
profile that changes nothing.

**Length is learned too.** Rosters mix formats: the real sheet has one
seven-character entry among 243 eight-character ones, and pinning a single
length would have silently lost that student. So the profile is a *family* of
per-length groups, each with its own alphabet and shape, and a lattice is judged
against the group for its own length. The matcher decides positional-versus-edit-
distance scoring **per candidate**, so a 7-character entry and an 8-character
entry are each scored the right way against the same utterance. Length also
feeds back into normalisation: the token `"ee"` resolves to `EE` for an
8-character roster and `E` for a 7-character one.

Applying it before matching resolves whole classes of ambiguity for free: at a
digits-only position, a spoken "oh" is the digit `0`, and the letter reading is
suppressed rather than left to compete.

Suppression is soft (weight × 0.05), never zero. The roster may be incomplete,
and a hard zero would make an out-of-roster student *unrecognisable* rather than
merely unlikely — a much worse failure.

Measured effect: no change in accuracy, auto-accept rate 95.5 % → 99.8 %. It
removes prompts, not errors.

---

## Confidence

Two numbers, deliberately separate.

**`fit`** — how well the audio explains one roster entry. The geometric mean of
per-position likelihoods. Low `fit` for *every* entry means the speaker did not
say a roll number.

**`posterior`** — how far ahead the leader is. A softmax over tempered
log-likelihoods across the roster. A perfect `fit` shared by two students is not
a confident match.

```
confidence = gate(fit) × posterior × asr_factor × (1 − unknown_token_penalty)
```

`gate()` ramps from 0 at `fit = 0.40` to 1 at `fit = 0.80`, so a poor acoustic
explanation cannot be rescued by a lopsided posterior.

### The calibration bug worth knowing about

The first implementation used the geometric mean for *both* the gate and the
posterior. That is wrong, and wrong in a way that looks fine: averaging over
eight positions dilutes a single decisive mismatch by a factor of eight, so
`DA26M017` scored 0.795 against an utterance of `DA26M016` — high enough to
crowd the posterior and cap a *perfect* match at 71 % confidence.

The fix is to keep the **sum** of log-likelihoods for the posterior (which is
what a posterior needs) and divide by length only for the gate. Exact matches
then score 0.99, and near-neighbours collapse to where they belong. The two
quantities answer different questions and must not share an implementation.

### Ambiguity is not noise

A tie and a mumble both produce low confidence, and treating them the same makes
the app either annoying or dangerous. `MatchResult.evidence` — `gate(fit)`
*without* the posterior — separates them:

| | evidence | confidence | response |
|---|---|---|---|
| mumble | low | low | ignore |
| genuine tie | high | low | **prompt with both options** |

---

## The confusion model

`P(heard | true)` per character pair, seeded by hand and refined by user
corrections.

Seeds are relative likelihoods against a self-match of 1.0: `O`↔`0` at 0.50,
`I`↔`1` at 0.42, down to 0.006 for unrelated pairs, with a 0.05 floor for
characters sharing a rhyme class (`B C D E G P T V Z 3` all rhyme with "ee" when
spelled aloud).

They are deliberately conservative. An inflated confusion value makes the
posterior mushy, which shows up as confirmation prompts on utterances that were
never ambiguous.

Updating is Dirichlet with a pseudo-count of 12, so one correction nudges the
model and thirty move it. A stray mis-click must not permanently teach the system
that `M` sounds like `7`. Learned values are capped at 0.75.

The supervision signal is **what the pipeline heard versus what the user settled
on** — not which suggestion they clicked past. Keying it off the latter loses the
most valuable case: the system produced the right roll number but with too little
confidence to act, and the transcript shows exactly which character it fumbled.

---

## Endpointing

Energy-based, dependency-free. `webrtcvad` is the usual choice, but it is a C
extension whose wheels lag new Python releases, and a failed `pip install` during
setup is worse than a slightly simpler detector.

The problem specific to this task: a spoken roll number contains **internal
pauses**. "D A … two six … M … oh one two". A naive silence detector ends the
utterance after "D A".

Three mechanisms:

- **Hangover (220 ms).** Speech state persists after energy drops, so
  inter-character gaps do not end the utterance.
- **Pre-roll (300 ms).** Audio from before detection is kept, so the onset is
  never clipped.
- **Voiced-time gate.** `min_utterance_ms` measures *speech*, not buffered
  audio. Measuring the buffer lets a single click through: the click triggers
  detection, the silence timeout buffers 800 ms of nothing, and the buffer
  clears the minimum. This was a real bug, caught by a test.

The noise floor adapts only while idle, so a long vowel cannot drag the floor up
and deafen the detector mid-utterance.

## Throughput: why there is a queue

The obvious implementation transcribes inline, inside the WebSocket receive
loop. That is wrong for how this application is actually used. Reading a
register means speaking continuously, and an inline `await transcribe(...)`
stops the loop calling `websocket.receive()` for the whole inference — a second
or more during which incoming audio backs up in the socket buffer and the level
meter freezes. Nothing is *lost* (the detector is driven by samples, not
wall-clock), but the application looks hung exactly when the user is going
fastest.

So the receive loop only ever does cheap work: read frames, run the endpointer,
push finished utterances onto a queue. A worker task drains that queue and
transcribes. The queue is unbounded on purpose — back-pressure here would mean
discarding a student's roll number, which is never the right trade — and its
depth is reported to the UI so a backlog is visible rather than mysterious.

This does not make inference faster. It makes the application honest about what
it is doing, and it stops intake and recognition contending for the same thread.

### Why partial results are off by default

A partial costs a full inference pass, and inference is serialised (one lock, one
speaker), so a partial in flight **delays the final result** — the one that
actually marks attendance. For a 1.5-second roll number the partial would land
barely before the real answer while making that answer slower. The setting
exists; the default is off.

---

## Attendance as an event log

`present` is never stored as a column. It is a fold over an append-only event
log.

```sql
attendance_events(session_id, roll_number, action, created_at, source,
                  raw_transcript, normalized, confidence, decision,
                  latency_ms, user_confirmed, was_corrected, corrected_from, …)
```

Two consequences:

- **Undo is exact.** It appends a compensating `unmark` rather than trying to
  reconstruct a previous state. Undoing twice removes the two most recent *live*
  marks, not the same one twice — which is why `last_mark()` intersects the
  event history with the current projection.
- **Provenance is free.** Every mark keeps the raw transcript, the normalised
  string and the final roll number separately, so an audit can distinguish "the
  ASR was wrong" from "the matcher was wrong".

---

## ASR backends

One interface (`ASREngine`), three implementations.

**mlx-whisper** — Whisper on the M4 GPU via Metal, with unified memory. No
host-to-device copy per utterance, which matters here because roll numbers are
short enough that fixed overhead dominates. Default on Apple Silicon.

**faster-whisper** — CTranslate2, int8 on CPU. Portable, dependency-light,
automatic fallback, and the right answer if MLX breaks after an OS update.

**mock** — deterministic, replays scripted transcripts. Not a toy: it is what
makes the end-to-end suite runnable without a microphone, and it lets an accuracy
change be attributed to the matcher rather than to model nondeterminism.

If none is installed the app still starts, in manual-entry mode. A missing model
degrades the app; it never blocks it.

### Decoder biasing

Whisper's `initial_prompt` is seeded with real roster prefixes and a sample of
entries, which establishes both the orthography (glued, uppercase alphanumerics)
and the vocabulary in use. The prompt window is 224 tokens and overflowing it
truncates *silently*, so the builder caps output at 700 characters and samples
across the roster rather than taking the first N — otherwise one prefix family
crowds out the rest.

This is a bias, not a constraint. The decoder can still emit anything, which is
exactly why the roster-aware matcher downstream is the component that actually
enforces the roster.

---

## Threading

Whisper backends are not thread-safe, and running two inferences at once on a
laptop just makes both slower. A single lock serialises them. Latency
predictability matters more than throughput here — there is only ever one person
speaking.

Transcription runs in a worker thread so a multi-hundred-millisecond call never
blocks the event loop; otherwise the level meter would freeze every time the user
stopped speaking, which reads as the app hanging.

---

## What is *not* here, and why

- **No ORM.** The schema is small and the queries are hand-written anyway. Every
  dependency avoided is one less thing that can break `setup.sh` on a fresh Mac.
- **No Docker, Redis, or auth.** One person, one laptop, one process.
- **No `webrtcvad`.** See above.
- **No word error rate anywhere.** For this task it is nearly meaningless — a
  transcript can have terrible WER and still yield the right student, and
  excellent WER while marking the wrong one. `exact_accuracy` and
  `false_accept_rate` are the metrics that matter.
