"""Concrete ASR backends.

Three implementations, one interface:

``MLXWhisperEngine``
    Whisper compiled for Apple's MLX framework.  Runs on the M4's GPU through
    Metal with unified memory, so there is no host/device copy on every
    utterance.  This is the fastest option on Apple Silicon and the default
    when MLX is importable.

``FasterWhisperEngine``
    Whisper via CTranslate2, int8-quantised on CPU.  Slower than MLX on an M4
    but dependency-light and completely portable, so it is the automatic
    fallback and the right choice if MLX ever misbehaves after an OS update.

``MockEngine``
    Deterministic, no model, no audio.  Replays scripted transcripts.  This is
    what makes the end-to-end test suite possible without a microphone, and it
    is also how the matching layer is benchmarked in isolation.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Dict, List, Optional, Sequence

import numpy as np

from app.asr.base import ASREngine, Transcription, logprob_to_confidence

log = logging.getLogger(__name__)

#: MLX community repositories, keyed by our size labels.
MLX_MODEL_REPOS: Dict[str, str] = {
    "tiny": "mlx-community/whisper-tiny.en-mlx",
    "base": "mlx-community/whisper-base.en-mlx",
    "small": "mlx-community/whisper-small.en-mlx",
    "medium": "mlx-community/whisper-medium.en-mlx",
    "large": "mlx-community/whisper-large-v3-turbo",
}

#: faster-whisper model identifiers.
CT2_MODEL_NAMES: Dict[str, str] = {
    "tiny": "tiny.en",
    "base": "base.en",
    "small": "small.en",
    "medium": "medium.en",
    "large": "large-v3-turbo",
}


class MLXWhisperEngine(ASREngine):
    """Whisper on Apple Silicon via MLX."""

    name = "mlx-whisper"

    def __init__(
        self,
        model_size: str = "small",
        language: str = "en",
        model_dir: Optional[Path] = None,
    ) -> None:
        super().__init__(model_size, language)
        self.model_dir = model_dir
        self._transcribe_fn = None

    @property
    def model_id(self) -> str:
        return MLX_MODEL_REPOS.get(self.model_size, MLX_MODEL_REPOS["small"])

    def load(self) -> None:
        import mlx_whisper  # noqa: F401  (import is the load)

        self._transcribe_fn = mlx_whisper.transcribe
        self._loaded = True
        log.info("MLX Whisper ready (%s)", self.model_id)

    def transcribe(
        self,
        audio: np.ndarray,
        *,
        sample_rate: int = 16000,
        prompt: Optional[str] = None,
        beam_size: int = 5,
        temperature: float = 0.0,
    ) -> Transcription:
        if not self._loaded:
            self.load()
        started = time.perf_counter()

        kwargs: Dict = {
            "path_or_hf_repo": self.model_id,
            "language": self.language,
            "temperature": temperature,
            "condition_on_previous_text": False,
            "fp16": True,
        }
        if prompt:
            kwargs["initial_prompt"] = prompt

        result = self._transcribe_fn(audio.astype(np.float32), **kwargs)  # type: ignore[misc]

        segments = result.get("segments") or []
        logprobs = [
            s.get("avg_logprob") for s in segments if s.get("avg_logprob") is not None
        ]
        avg = sum(logprobs) / len(logprobs) if logprobs else None

        return Transcription(
            text=(result.get("text") or "").strip(),
            confidence=logprob_to_confidence(avg),
            language=result.get("language", self.language),
            duration_ms=int(len(audio) / sample_rate * 1000),
            latency_ms=int((time.perf_counter() - started) * 1000),
            engine=self.name,
            model=self.model_id,
            raw={"segments": len(segments), "avg_logprob": avg},
        )


class FasterWhisperEngine(ASREngine):
    """Whisper via CTranslate2 -- portable CPU fallback."""

    name = "faster-whisper"

    def __init__(
        self,
        model_size: str = "small",
        language: str = "en",
        model_dir: Optional[Path] = None,
        compute_type: str = "int8",
    ) -> None:
        super().__init__(model_size, language)
        self.model_dir = model_dir
        self.compute_type = compute_type
        self._model = None

    @property
    def model_id(self) -> str:
        return CT2_MODEL_NAMES.get(self.model_size, "small.en")

    def load(self) -> None:
        from faster_whisper import WhisperModel

        self._model = WhisperModel(
            self.model_id,
            device="cpu",  # CTranslate2 has no Metal backend; int8 CPU is the fast path
            compute_type=self.compute_type,
            download_root=str(self.model_dir) if self.model_dir else None,
        )
        self._loaded = True
        log.info("faster-whisper ready (%s, %s)", self.model_id, self.compute_type)

    def transcribe(
        self,
        audio: np.ndarray,
        *,
        sample_rate: int = 16000,
        prompt: Optional[str] = None,
        beam_size: int = 5,
        temperature: float = 0.0,
    ) -> Transcription:
        if not self._loaded:
            self.load()
        started = time.perf_counter()

        segments, info = self._model.transcribe(  # type: ignore[union-attr]
            audio.astype(np.float32),
            language=self.language,
            beam_size=beam_size,
            temperature=temperature,
            initial_prompt=prompt,
            condition_on_previous_text=False,
            vad_filter=False,  # endpointing is handled upstream
        )
        collected = list(segments)
        text = " ".join(s.text.strip() for s in collected).strip()
        logprobs = [s.avg_logprob for s in collected if s.avg_logprob is not None]
        avg = sum(logprobs) / len(logprobs) if logprobs else None

        return Transcription(
            text=text,
            confidence=logprob_to_confidence(avg),
            language=getattr(info, "language", self.language),
            duration_ms=int(len(audio) / sample_rate * 1000),
            latency_ms=int((time.perf_counter() - started) * 1000),
            engine=self.name,
            model=self.model_id,
            raw={"segments": len(collected), "avg_logprob": avg},
        )


class MockEngine(ASREngine):
    """Deterministic engine that replays a scripted list of transcripts.

    Not a toy: this is the backbone of the automated end-to-end tests and of
    the matching benchmark, both of which need a *reproducible* ASR so that a
    change in accuracy can be attributed to the matcher rather than to model
    nondeterminism.
    """

    name = "mock"

    def __init__(
        self,
        model_size: str = "mock",
        language: str = "en",
        script: Optional[Sequence[str]] = None,
        latency_ms: int = 5,
        confidence: float = 0.95,
    ) -> None:
        super().__init__(model_size, language)
        self.script: List[str] = list(script or [])
        self.latency_ms = latency_ms
        self.confidence = confidence
        self.calls = 0
        self.last_prompt: Optional[str] = None

    def load(self) -> None:
        self._loaded = True

    def warmup(self, sample_rate: int = 16000) -> None:
        """No-op.

        The base implementation runs a throwaway inference to pay one-off
        model-loading costs.  A mock has none, and letting it run would consume
        a scripted transcript before the test ever sends audio -- which is a
        confusing way to fail.
        """
        self._loaded = True

    def push(self, *transcripts: str) -> None:
        self.script.extend(transcripts)

    def transcribe(
        self,
        audio: np.ndarray,
        *,
        sample_rate: int = 16000,
        prompt: Optional[str] = None,
        beam_size: int = 5,
        temperature: float = 0.0,
    ) -> Transcription:
        if not self._loaded:
            self.load()
        self.last_prompt = prompt
        text = self.script[self.calls] if self.calls < len(self.script) else ""
        self.calls += 1
        time.sleep(self.latency_ms / 1000.0)
        return Transcription(
            text=text,
            confidence=self.confidence,
            duration_ms=int(len(audio) / sample_rate * 1000) if audio.size else 0,
            latency_ms=self.latency_ms,
            engine=self.name,
            model="mock",
        )
