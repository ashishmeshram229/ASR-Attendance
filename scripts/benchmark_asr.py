#!/usr/bin/env python3
"""Benchmark the available ASR backends on this machine.

Measures what actually matters for attendance:

* **Latency** per utterance, including the fixed overhead that dominates when
  utterances are only one or two seconds long.  Mean and p95, because the
  occasional slow call is what the user notices.
* **Exact roll accuracy** when recordings with known labels are supplied.

Run it before trusting any default.  The engine chosen by ``auto`` is a
reasonable guess; this is the measurement.

Usage
-----
    python scripts/benchmark_asr.py                       # latency, synthetic audio
    python scripts/benchmark_asr.py --engines mlx-whisper faster-whisper
    python scripts/benchmark_asr.py --audio-dir data/calibration --labels labels.csv
"""

from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
import time
import wave
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.asr.base import ASREngine  # noqa: E402
from app.asr.engines import FasterWhisperEngine, MLXWhisperEngine  # noqa: E402
from app.asr.prompt import build_prompt  # noqa: E402
from app.asr.registry import available_engines  # noqa: E402
from app.config import Settings, get_platform  # noqa: E402
from app.matching.confusion import ConfusionModel  # noqa: E402
from app.matching.profile import RosterProfile  # noqa: E402
from app.personalization.evaluate import evaluate_transcripts  # noqa: E402


def synthetic_utterance(seconds: float = 1.6, sample_rate: int = 16000) -> np.ndarray:
    """Speech-shaped noise.

    Not speech, and not intended to be: this measures the *fixed cost* of a
    call -- feature extraction, encoder pass, decode setup -- which is what
    dominates when every utterance is under two seconds.  Accuracy needs real
    recordings; use ``--audio-dir`` for that.
    """
    rng = np.random.default_rng(7)
    n = int(seconds * sample_rate)
    noise = rng.normal(0, 0.05, n).astype(np.float32)
    envelope = np.abs(np.sin(np.linspace(0, np.pi * 6, n))).astype(np.float32)
    return noise * envelope


def load_wavs(directory: Path) -> List[Tuple[str, np.ndarray]]:
    out: List[Tuple[str, np.ndarray]] = []
    for path in sorted(directory.glob("*.wav")):
        with wave.open(str(path), "rb") as wav:
            if wav.getsampwidth() != 2:
                continue
            frames = wav.readframes(wav.getnframes())
        audio = np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32768.0
        out.append((path.stem, audio))
    return out


def build_engine(name: str, size: str, model_dir: Path) -> Optional[ASREngine]:
    if name == "mlx-whisper":
        return MLXWhisperEngine(size, "en", model_dir)
    if name == "faster-whisper":
        return FasterWhisperEngine(size, "en", model_dir)
    return None


def bench_engine(
    engine: ASREngine,
    clips: List[Tuple[str, np.ndarray]],
    prompt: Optional[str],
    runs: int,
) -> Dict:
    print(f"\n  Loading {engine.name} ({engine.model_id}) ...", flush=True)
    load_start = time.perf_counter()
    try:
        engine.load()
    except Exception as exc:
        return {"engine": engine.name, "error": f"{type(exc).__name__}: {exc}"}
    load_ms = (time.perf_counter() - load_start) * 1000

    # Warm-up is excluded from the numbers: the first call pays one-off costs
    # that never recur, and including it would make the model look slower than
    # it is in use.
    engine.warmup()

    latencies: List[float] = []
    transcripts: List[Tuple[str, str]] = []
    for _ in range(runs):
        for label, audio in clips:
            started = time.perf_counter()
            result = engine.transcribe(audio, prompt=prompt)
            latencies.append((time.perf_counter() - started) * 1000)
            transcripts.append((result.text, label))

    ordered = sorted(latencies)
    audio_ms = sum(len(a) for _, a in clips) / 16000 * 1000
    mean = statistics.fmean(ordered)
    return {
        "engine": engine.name,
        "model": engine.model_id,
        "load_ms": round(load_ms, 1),
        "calls": len(ordered),
        "mean_latency_ms": round(mean, 1),
        "median_latency_ms": round(statistics.median(ordered), 1),
        "p95_latency_ms": round(ordered[max(0, int(len(ordered) * 0.95) - 1)], 1),
        "min_latency_ms": round(ordered[0], 1),
        "max_latency_ms": round(ordered[-1], 1),
        "realtime_factor": round(mean / (audio_ms / max(1, len(clips))), 3),
        "transcripts": transcripts,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engines", nargs="*", default=None)
    parser.add_argument("--model-size", default=None)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--audio-dir", type=Path, default=None)
    parser.add_argument("--labels", type=Path, default=None,
                        help="CSV of filename,expected_roll for accuracy")
    parser.add_argument("--roster", type=Path, default=None)
    parser.add_argument("--json", type=Path, default=None)
    args = parser.parse_args()

    settings = Settings()
    platform_info = get_platform()
    size = args.model_size or settings.asr_model_size

    print("=" * 68)
    print("  ASR BENCHMARK")
    print("=" * 68)
    print(f"  Machine      : {platform_info.chip}")
    print(f"  Apple Silicon: {platform_info.is_apple_silicon}")
    print(f"  Model size   : {size}")

    installed = available_engines()
    names = args.engines or [n for n, ok in installed.items() if ok and n != "mock"]
    if not names:
        print("\n  No ASR backend is installed.")
        print("  Install one with:  pip install -r backend/requirements-asr.txt")
        return 1

    rolls: List[str] = []
    if args.roster and args.roster.exists():
        with args.roster.open(newline="", encoding="utf-8-sig") as handle:
            for row in csv.reader(handle):
                for cell in row:
                    clean = "".join(c for c in cell.upper() if c.isalnum())
                    if len(clean) == 8:
                        rolls.append(clean)
                        break
    prompt = build_prompt(rolls) if rolls else None
    if prompt:
        print(f"  Roster prompt: {len(rolls)} entries")

    if args.audio_dir and args.audio_dir.exists():
        clips = load_wavs(args.audio_dir)
        print(f"  Audio        : {len(clips)} recordings from {args.audio_dir}")
    else:
        clips = [("synthetic", synthetic_utterance())]
        print("  Audio        : synthetic 1.6 s clip (latency only)")

    if not clips:
        print("\n  No audio to benchmark.")
        return 1

    labels: Dict[str, str] = {}
    if args.labels and args.labels.exists():
        with args.labels.open(newline="", encoding="utf-8-sig") as handle:
            for row in csv.reader(handle):
                if len(row) >= 2:
                    labels[row[0].strip()] = row[1].strip().upper()

    results = []
    for name in names:
        if not installed.get(name):
            print(f"\n  {name}: not installed, skipping")
            continue
        engine = build_engine(name, size, Path(settings.model_dir))
        if engine is None:
            continue
        results.append(bench_engine(engine, clips, prompt, args.runs))

    print("\n" + "=" * 68)
    print("  LATENCY")
    print("=" * 68)
    print(f"  {'engine':<18}{'load':>9}{'mean':>9}{'p95':>9}{'max':>9}{'RTF':>8}")
    for r in results:
        if "error" in r:
            print(f"  {r['engine']:<18}  failed: {r['error']}")
            continue
        print(
            f"  {r['engine']:<18}{r['load_ms']:>8.0f}ms{r['mean_latency_ms']:>8.0f}ms"
            f"{r['p95_latency_ms']:>8.0f}ms{r['max_latency_ms']:>8.0f}ms"
            f"{r['realtime_factor']:>8.2f}"
        )

    if labels and rolls:
        print("\n" + "=" * 68)
        print("  ACCURACY (labelled recordings)")
        print("=" * 68)
        profile = RosterProfile.from_roster(rolls)
        for r in results:
            if "error" in r:
                continue
            cases = [
                (text, labels[name])
                for text, name in r["transcripts"]
                if name in labels
            ]
            if not cases:
                continue
            metrics = evaluate_transcripts(
                cases, rolls, profile, ConfusionModel(), settings, label=r["engine"]
            )
            print(f"\n  {r['engine']}")
            print(f"    Exact roll accuracy  : {metrics.exact_accuracy:.1%}")
            print(f"    Character accuracy   : {metrics.character_accuracy:.1%}")
            print(f"    Auto-accept rate     : {metrics.auto_accept_rate:.1%}")
            print(f"    False accept rate    : {metrics.false_accept_rate:.2%}")

    print(
        "\n  Note: latency here is per utterance, not per second of audio.\n"
        "  For 1-2 second roll numbers the fixed overhead dominates, which is\n"
        "  why an engine with a better real-time factor on long audio is not\n"
        "  automatically the better choice for this task."
    )

    if args.json:
        payload = [{k: v for k, v in r.items() if k != "transcripts"} for r in results]
        args.json.write_text(json.dumps(payload, indent=2))
        print(f"\n  Wrote {args.json}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
