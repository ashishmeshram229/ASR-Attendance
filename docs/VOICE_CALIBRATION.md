# Voice calibration and personalisation

## What this is not

It is not fine-tuning. No model weights change. Training Whisper on a laptop
would take hours, need far more than a few minutes of your speech, and risk
making the model worse in ways that are hard to detect.

## What it actually does

Personalisation here is a **lightweight correction layer** sitting between the
acoustic model and the roster matcher.

```
Whisper  →  transcript  →  normalise  →  match against roster
                                            ↑
                                   confusion model P(heard | true)
                                            ↑
                              your corrections and calibration samples
```

The confusion model starts from hand-seeded priors (`O`↔`0`, `I`↔`1`, `M`↔`N`,
and a phonetic rhyme-class fallback) and moves towards you as evidence arrives.

## Where the evidence comes from

**Corrections during attendance.** Every time you fix a recognition, the
pipeline records what it heard and what you settled on. If the two are the same
length they are aligned position by position and each disagreement becomes a
labelled example. Unequal lengths are logged but not aligned — a wrong alignment
teaches the model nonsense.

Over a term this is a meaningful amount of supervision for a model this small.

**Calibration recordings.** Faster, and deliberate. You read a short script:

- letters A–Z in groups of five
- digits 0–9 in groups of five
- a sample of real roll numbers from your roster

Each recording is transcribed once by the same engine used in production. The
difference between what you said and what came back is the same kind of labelled
example. One forward pass per prompt — which is the whole reason this takes
minutes rather than hours.

Reading "A B C D E" in one breath rather than "A" twenty-six times is both
faster and closer to how roll numbers are actually spoken.

## Updating

Dirichlet, with a pseudo-count of 12 for the prior:

```
P(heard | true) = (12 × prior + observed) / (12 + total_for_this_character)
```

Consequences that matter:

- **One correction nudges; thirty move it.** A stray mis-click must not
  permanently teach the system that `M` sounds like `7`.
- **Evidence is per true character.** A character you never mispronounce is not
  dragged around by another character's data.
- **Learned values cap at 0.75.** No single habit can dominate the posterior.

## Measuring whether it helped

This is the part that is usually skipped, and skipping it is how people end up
believing in personalisation that does nothing.

**Calibration → Run comparison** splits your recordings so the personalised model
is evaluated only on samples it never learned from, then reports both:

| Metric | Base | Personalised |
|---|---|---|
| Exact roll accuracy | … | … |
| Character accuracy | … | … |
| Auto-accept rate | … | … |
| False accept rate | … | … |

Read it honestly:

- **Under ~2 percentage points on a few dozen samples is noise.** The page says
  so rather than dressing it up as an improvement.
- **Higher accuracy with a higher false-accept rate is not a win.** It means the
  model became more confident, not more correct.
- **If personalisation is worse, keep the base model.** Settings →
  Personalisation → *Reset what has been learned*.

## Inspecting it

**Settings → Personalisation** lists every learned confusion with its prior and
its current posterior. If something implausible has accumulated — usually from a
mis-click — you can see it there and reset.

## Privacy

- Calibration audio is stored in `data/calibration/` **only** so the comparison
  above can be re-run. It never leaves your machine.
- *Delete calibration data* removes the recordings **and** their database rows
  together.
- Attendance recognitions do not store audio unless you explicitly enable it in
  Settings → Privacy.
- The confusion model itself is a table of character-pair counts. There is no
  voice print, no embedding, and nothing that could reconstruct your speech.

## When to bother

Calibration is worth the ten minutes if:

- you are correcting the same character repeatedly (check Settings for the
  pattern), or
- your roll-number prefixes contain characters Whisper handles badly.

If recognition already feels reliable, skip it. The roster constraint and the
positional prior are doing most of the work, and they need no calibration at all.
