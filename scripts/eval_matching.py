#!/usr/bin/env python3
"""Evaluate the matching pipeline against a synthetic ASR error model.

Why synthetic?  Because it isolates the variable that matters.  Real recordings
mix acoustic-model error with matching error, so a change in end-to-end
accuracy cannot be attributed to either.  This harness holds the error model
fixed and reproducible, which makes it possible to say whether a change to the
normaliser, the confusion priors or the thresholds actually helped.

It is not a substitute for measuring on real audio -- ``scripts/benchmark_asr.py``
does that.  It is the fast inner loop.

Usage
-----
    python scripts/eval_matching.py                    # default corpus
    python scripts/eval_matching.py --roster data/roster/sample_roster.csv
    python scripts/eval_matching.py --sweep            # threshold sweep
"""

from __future__ import annotations

import argparse
import csv
import random
import sys
from pathlib import Path
from typing import List, Sequence, Tuple

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.config import Settings  # noqa: E402
from app.matching.confusion import ConfusionModel  # noqa: E402
from app.matching.decision import DecisionThresholds  # noqa: E402
from app.matching.profile import RosterProfile  # noqa: E402
from app.personalization.evaluate import evaluate_transcripts  # noqa: E402

LETTER_NAMES = {
    "A": "ay", "B": "bee", "C": "see", "D": "dee", "E": "ee", "F": "ef",
    "G": "gee", "H": "aitch", "I": "eye", "J": "jay", "K": "kay", "L": "el",
    "M": "em", "N": "en", "O": "oh", "P": "pee", "Q": "cue", "R": "ar",
    "S": "ess", "T": "tee", "U": "you", "V": "vee", "W": "double u",
    "X": "ex", "Y": "why", "Z": "zee",
}
NATO_NAMES = {
    "A": "alpha", "B": "bravo", "C": "charlie", "D": "delta", "E": "echo",
    "F": "foxtrot", "G": "golf", "H": "hotel", "I": "india", "J": "juliet",
    "K": "kilo", "L": "lima", "M": "mike", "N": "november", "O": "oscar",
    "P": "papa", "Q": "quebec", "R": "romeo", "S": "sierra", "T": "tango",
    "U": "uniform", "V": "victor", "W": "whiskey", "X": "xray", "Y": "yankee",
    "Z": "zulu",
}
DIGIT_NAMES = {
    "0": "zero", "1": "one", "2": "two", "3": "three", "4": "four",
    "5": "five", "6": "six", "7": "seven", "8": "eight", "9": "nine",
}
#: How an ASR actually mangles characters, independent of our own priors --
#: using the same table the matcher uses would make the evaluation circular.
ASR_SLIPS = {
    "0": ["O"], "1": ["I", "L"], "5": ["S"], "8": ["B"], "2": ["Z"],
    "O": ["0"], "I": ["1"], "S": ["5"], "B": ["8"], "Z": ["2"],
    "M": ["N"], "N": ["M"], "D": ["T"], "T": ["D"], "E": ["B"], "C": ["Z"],
}
NOISE_UTTERANCES = [
    "okay next please", "um", "right then everyone", "settle down",
    "who is next", "thank you", "hmm", "yes go ahead",
]


def load_roster(path: Path | None) -> List[str]:
    if path is None:
        prefixes = ["DA26M", "DA26C", "EE25S", "CE23S", "MM23B", "ED23D", "MA25H"]
        rolls = [f"{p}{i:03d}" for p in prefixes for i in range(1, 36)]
        # A handful of 7-character entries, because real rosters mix formats.
        rolls += [f"IC4538{i}" for i in range(1, 6)]
        return rolls
    rolls: List[str] = []
    with path.open(newline="", encoding="utf-8-sig") as handle:
        for row in csv.reader(handle):
            for cell in row:
                clean = "".join(c for c in cell.upper() if c.isalnum())
                # Any plausible length: rosters mix formats, and filtering to a
                # single length here would quietly evaluate the wrong corpus.
                if 4 <= len(clean) <= 16 and not clean.startswith("ROLL"):
                    rolls.append(clean)
                    break
    return rolls


def render(roll: str, style: str) -> str:
    """Render a character string in one of the styles a speaker/ASR produces."""
    if style == "glued":
        return roll
    if style == "spaced":
        return " ".join(roll)
    if style == "letter-names":
        return " ".join(LETTER_NAMES.get(c, DIGIT_NAMES.get(c, c)) for c in roll)
    if style == "nato":
        return " ".join(
            NATO_NAMES[c] if c.isalpha() else DIGIT_NAMES.get(c, c) for c in roll
        )
    # The "grouped" and "natural" styles describe how an LLDDLDDD identifier is
    # spoken.  For any other shape they are meaningless, so fall back to a
    # style that is always valid rather than slicing a string that is too short.
    if style in ("grouped", "natural") and len(roll) != 8:
        return render(roll, "spaced")
    if style == "grouped":
        tail = " ".join(DIGIT_NAMES.get(c, c) for c in roll[5:])
        return f"{roll[:2]} {roll[2:4]} {roll[4]} {tail}"
    if style == "natural":
        tail = " ".join(DIGIT_NAMES.get(c, c) for c in roll[5:])
        return f"{roll[0]} {roll[1]} {_tens_phrase(roll[2:4])} {roll[4]} {tail}"
    raise ValueError(style)


STYLES = ["glued", "spaced", "letter-names", "nato", "grouped", "natural"]


def spoken_variants(roll: str, rng: random.Random) -> List[Tuple[str, str]]:
    """Realistic ways a clean utterance of ``roll`` might be transcribed."""
    glued = roll
    spaced = " ".join(roll)
    letters = " ".join(
        LETTER_NAMES.get(c, DIGIT_NAMES.get(c, c)) for c in roll
    )
    nato = " ".join(
        NATO_NAMES[c] if c.isalpha() else DIGIT_NAMES[c] for c in roll
    )
    grouped = f"{roll[:2]} {roll[2:4]} {roll[4]} {' '.join(DIGIT_NAMES[c] for c in roll[5:])}"
    tens = roll[2:4]
    natural = (
        f"{roll[0]} {roll[1]} {_tens_phrase(tens)} {roll[4]} "
        f"{' '.join(DIGIT_NAMES[c] for c in roll[5:])}"
    )
    return [
        ("glued", glued),
        ("spaced", spaced),
        ("letter-names", letters),
        ("nato", nato),
        ("grouped", grouped),
        ("natural", natural),
    ]


def render_loose(heard: str, style: str) -> str:
    """Render a possibly-multi-character corruption in the given style."""
    if style in ("glued",):
        return heard
    if style in ("spaced",) or (style in ("grouped", "natural") and len(heard) != 8):
        return " ".join(heard)
    parts = []
    for ch in heard:
        if style == "letter-names":
            parts.append(LETTER_NAMES.get(ch, DIGIT_NAMES.get(ch, ch)))
        elif style == "nato":
            parts.append(
                NATO_NAMES.get(ch, DIGIT_NAMES.get(ch, ch)) if ch.isalpha()
                else DIGIT_NAMES.get(ch, ch)
            )
        else:
            parts.append(DIGIT_NAMES.get(ch, ch) if ch.isdigit() else ch)
    return " ".join(parts)


def _tens_phrase(two_digits: str) -> str:
    value = int(two_digits)
    tens = {2: "twenty", 3: "thirty", 4: "forty", 5: "fifty", 6: "sixty"}
    unit = DIGIT_NAMES[str(value % 10)]
    if value // 10 in tens and value % 10:
        return f"{tens[value // 10]} {unit}"
    return " ".join(DIGIT_NAMES[c] for c in two_digits)


def corrupt(roll: str, rng: random.Random, rate: float, *, single_char: bool = False) -> str:
    """Simulate the ASR mishearing individual characters of the identifier.

    Applied to the *identifier*, then rendered into a spoken style -- not to
    the rendered text.  Corrupting rendered text would mangle the insides of
    words like "delta", which is not a failure mode any real ASR has, and
    would make the evaluation measure the wrong thing.
    """
    out = []
    for ch in roll:
        if ch in ASR_SLIPS and rng.random() < rate:
            choices = ASR_SLIPS[ch]
            if single_char:
                choices = [c for c in choices if len(c) == 1] or [ch]
            out.append(rng.choice(choices))
        else:
            out.append(ch)
    return "".join(out)


def build_cases(
    rolls: Sequence[str], rng: random.Random, *, error_rate: float, noise: int
) -> List[Tuple[str, str]]:
    cases: List[Tuple[str, str]] = []
    for roll in rolls:
        for style in STYLES:
            heard = corrupt(
                roll, rng, error_rate, single_char=style in ("glued", "spaced")
            )
            # A slip may expand one character into a word ("0" -> "oh"), so the
            # rendered form is built from whatever the ASR "heard".
            cases.append((render_loose(heard, style), roll))
    for _ in range(noise):
        cases.append((rng.choice(NOISE_UTTERANCES), "__NONE__"))
    rng.shuffle(cases)
    return cases


def report(metrics, title: str) -> None:
    print(f"\n  {title}")
    print(f"  {'-' * len(title)}")
    print(f"  Samples                  : {metrics.samples}")
    print(f"  Exact roll accuracy      : {metrics.exact_accuracy:6.1%}")
    print(f"  Character accuracy       : {metrics.character_accuracy:6.1%}")
    print(f"  Auto-accept rate         : {metrics.auto_accept_rate:6.1%}")
    print(f"  Auto-accept accuracy     : {metrics.auto_accept_accuracy:6.1%}")
    print(f"  FALSE ACCEPT RATE        : {metrics.false_accept_rate:6.2%}  <- minimise")
    print(f"  Needs confirmation       : {metrics.correction_rate:6.1%}")
    print(f"  Decision breakdown       : {metrics.details.get('decisions')}")
    failures = metrics.details.get("failures", [])
    bad = [f for f in failures if f["severity"] == "false_accept"]
    if bad:
        print(f"\n  {len(bad)} false accept(s) -- these mark the WRONG student:")
        for f in bad[:5]:
            print(
                f"    {f['transcript']!r:44} expected {f['expected']} "
                f"got {f['predicted']} @ {f['confidence']}"
            )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--roster", type=Path, default=None)
    parser.add_argument("--error-rate", type=float, default=0.06)
    parser.add_argument("--noise", type=int, default=60)
    parser.add_argument("--seed", type=int, default=20260831)
    parser.add_argument("--sweep", action="store_true", help="sweep thresholds")
    args = parser.parse_args()

    rng = random.Random(args.seed)
    rolls = load_roster(args.roster)
    if not rolls:
        print("No roll numbers found", file=sys.stderr)
        return 1

    profile = RosterProfile.from_roster(rolls)
    cases = build_cases(rolls, rng, error_rate=args.error_rate, noise=args.noise)
    settings = Settings()

    print("=" * 68)
    print("  MATCHING EVALUATION (synthetic ASR error model)")
    print("=" * 68)
    print(f"  Roster           : {len(rolls)} students, pattern {profile.pattern}")
    print(f"  Roll lengths     : {sorted(profile.lengths)} (learned from the roster)")
    print(f"  Utterances       : {len(cases)} ({args.noise} of them pure noise)")
    print(f"  ASR slip rate    : {args.error_rate:.0%} per character")

    # Noise cases expect "__NONE__", which no roster entry matches, so any
    # auto-confirm on them is correctly counted as a false accept.
    real = [c for c in cases if c[1] != "__NONE__"]
    noise_cases = [c for c in cases if c[1] == "__NONE__"]

    metrics = evaluate_transcripts(
        real, rolls, profile, ConfusionModel(), settings, label="with roster prior"
    )
    report(metrics, "Spoken roll numbers (positional prior + confusion model)")

    noise_metrics = evaluate_transcripts(
        noise_cases, rolls, profile, ConfusionModel(), settings, label="noise"
    )
    rejected = noise_metrics.details["decisions"]
    marked = rejected.get("auto_confirmed", 0)
    print("\n  Noise rejection")
    print("  ---------------")
    print(f"  Non-roll utterances      : {len(noise_cases)}")
    print(f"  Correctly not marked     : {len(noise_cases) - marked}"
          f"  ({(len(noise_cases) - marked) / max(1, len(noise_cases)):.1%})")
    print(f"  Wrongly auto-marked      : {marked}")
    print(f"  Breakdown                : {rejected}")

    without = evaluate_transcripts(
        real, rolls, None, ConfusionModel(), settings, label="no positional prior"
    )
    report(without, "Ablation: positional prior disabled")

    print("\n  Effect of the positional prior")
    print("  ------------------------------")
    print(
        f"  Exact accuracy    {without.exact_accuracy:6.1%} -> {metrics.exact_accuracy:6.1%}"
        f"   ({metrics.exact_accuracy - without.exact_accuracy:+.1%})"
    )
    print(
        f"  Auto-accept rate  {without.auto_accept_rate:6.1%} -> {metrics.auto_accept_rate:6.1%}"
        f"   ({metrics.auto_accept_rate - without.auto_accept_rate:+.1%})"
    )
    print(
        "\n  The prior's value is fewer interruptions, not higher accuracy: it\n"
        "  resolves letter/digit ambiguity that the roster search would have\n"
        "  resolved anyway, but with enough certainty to skip the prompt."
    )

    if args.sweep:
        print("\n" + "=" * 68)
        print("  THRESHOLD SWEEP")
        print("=" * 68)
        print(f"  {'auto':>6} {'floor':>6} {'margin':>7} "
              f"{'auto-rate':>10} {'false-acc':>10} {'exact':>8}")
        for auto in (0.90, 0.93, 0.95, 0.97, 0.99):
            for margin in (0.15, 0.25, 0.35):
                swept = Settings(
                    auto_confirm_threshold=auto,
                    confirm_threshold=0.80,
                    min_margin=margin,
                )
                m = evaluate_transcripts(
                    real, rolls, profile, ConfusionModel(), swept, label="sweep"
                )
                print(
                    f"  {auto:6.2f} {0.80:6.2f} {margin:7.2f} "
                    f"{m.auto_accept_rate:9.1%} {m.false_accept_rate:9.2%} "
                    f"{m.exact_accuracy:7.1%}"
                )
        print(
            "\n  Read this table by picking the highest auto-accept rate whose\n"
            "  false-accept rate you can live with -- not the highest accuracy."
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
