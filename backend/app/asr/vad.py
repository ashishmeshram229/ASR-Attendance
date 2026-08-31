"""Voice activity detection and utterance endpointing.

Deliberately dependency-free.  ``webrtcvad`` is the usual choice, but it is a C
extension whose wheels lag new Python releases, and a failed ``pip install``
during ``setup.sh`` is a worse outcome than a slightly simpler detector.  For a
close-talking microphone reading short identifiers, an adaptive energy gate
with a zero-crossing sanity check performs well.

The design problem specific to this application (section 18) is that a spoken
roll number contains *internal pauses*: "D A ... two five ... M ... oh one
six".  A naive silence detector cuts after "D A".  Two mechanisms prevent that:

* The silence timeout is measured only after a minimum amount of speech.
* A ``hangover`` keeps the detector in the speech state briefly after energy
  drops, so inter-character gaps do not end the utterance.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from enum import Enum
from typing import Deque, List, Optional

import numpy as np

from app.asr.base import rms_dbfs


class VadState(str, Enum):
    IDLE = "idle"
    SPEECH = "speech"
    TRAILING = "trailing"


@dataclass
class VadEvent:
    """Emitted when the detector's view of the world changes."""

    kind: str  # "speech_start" | "partial" | "utterance" | "level"
    audio: Optional[np.ndarray] = None
    duration_ms: int = 0
    level_db: float = -120.0
    noise_floor_db: float = -60.0
    speech: bool = False


@dataclass
class VadConfig:
    sample_rate: int = 16000
    frame_ms: int = 20
    #: Energy above the adaptive noise floor that counts as speech.
    threshold_db: float = 9.0
    #: User-facing sensitivity multiplier; >1 makes the detector more eager.
    sensitivity: float = 1.0
    #: Trailing silence that ends an utterance.  See the note on
    #: ``Settings.silence_timeout_ms`` for why this is 400 rather than 700.
    silence_timeout_ms: int = 400
    #: Speech shorter than this is discarded as a cough or a door.
    min_utterance_ms: int = 350
    #: Hard ceiling so a stuck stream cannot buffer without limit.
    max_utterance_ms: int = 6000
    #: Speech state persists this long after energy drops, so the gaps between
    #: spoken characters do not end the utterance prematurely.
    hangover_ms: int = 220
    #: Audio kept from before speech was detected, so the onset is not clipped.
    pre_roll_ms: int = 300
    #: Emit partial transcripts while the user is still speaking.  See the
    #: note on ``Settings.partial_results`` for why this defaults to off.
    partial_results: bool = False
    partial_interval_ms: int = 700

    @property
    def frame_samples(self) -> int:
        return int(self.sample_rate * self.frame_ms / 1000)


class VoiceActivityDetector:
    """Streaming endpointer.  Feed it frames, get utterances back."""

    def __init__(self, config: Optional[VadConfig] = None) -> None:
        self.config = config or VadConfig()
        self.reset()

    # -- lifecycle ---------------------------------------------------------
    def reset(self) -> None:
        cfg = self.config
        self.state = VadState.IDLE
        self._buffer: List[np.ndarray] = []
        self._pre_roll: Deque[np.ndarray] = deque(
            maxlen=max(1, int(cfg.pre_roll_ms / cfg.frame_ms))
        )
        self._speech_ms = 0
        self._voiced_ms = 0
        self._silence_ms = 0
        self._hangover_ms = 0
        self._since_partial_ms = 0
        self._noise_floor_db: float = -55.0
        self._calibrated_frames = 0
        self._pending: List[np.ndarray] = []

    def configure(self, **updates) -> None:
        for key, value in updates.items():
            if value is not None and hasattr(self.config, key):
                setattr(self.config, key, value)
        self.reset()

    # -- inspection --------------------------------------------------------
    @property
    def noise_floor_db(self) -> float:
        return self._noise_floor_db

    @property
    def buffered_ms(self) -> int:
        """Total audio held for the current utterance, silence included."""
        return self._speech_ms

    @property
    def voiced_ms(self) -> int:
        """Audio actually classified as speech.

        Kept separate from :attr:`buffered_ms` because the minimum-utterance
        gate must measure speech: a single click followed by the silence
        timeout buffers hundreds of milliseconds of *nothing*, and gating on
        the buffer length would let every door slam through as an utterance.
        """
        return self._voiced_ms

    # -- streaming ---------------------------------------------------------
    def push(self, samples: np.ndarray) -> List[VadEvent]:
        """Feed arbitrary-length float32 audio; returns any events produced."""
        events: List[VadEvent] = []
        if samples.size == 0:
            return events

        self._pending.append(samples.astype(np.float32, copy=False))
        pending = np.concatenate(self._pending) if len(self._pending) > 1 else self._pending[0]
        frame_len = self.config.frame_samples
        offset = 0
        while offset + frame_len <= pending.size:
            events.extend(self._process_frame(pending[offset : offset + frame_len]))
            offset += frame_len
        remainder = pending[offset:]
        self._pending = [remainder] if remainder.size else []
        return events

    def flush(self) -> Optional[VadEvent]:
        """End the current utterance immediately (user pressed stop)."""
        if self.state == VadState.IDLE or self._voiced_ms < self.config.min_utterance_ms:
            self._start_idle()
            return None
        return self._emit_utterance()

    # -- internals ---------------------------------------------------------
    def _process_frame(self, frame: np.ndarray) -> List[VadEvent]:
        cfg = self.config
        events: List[VadEvent] = []

        level = rms_dbfs(frame)
        threshold = self._noise_floor_db + cfg.threshold_db / max(0.2, cfg.sensitivity)
        # Cast explicitly: numpy comparisons yield ``np.bool_``, which is not
        # JSON-serialisable and would break the live level meter the moment it
        # reached the WebSocket.
        is_speech = bool(level > threshold and self._zero_crossing_ok(frame))

        # Adapt the noise floor only while idle, so a long vowel cannot drag
        # the floor up and deafen the detector mid-utterance.
        if self.state == VadState.IDLE and not is_speech:
            alpha = 0.15 if self._calibrated_frames < 25 else 0.02
            self._noise_floor_db = (1 - alpha) * self._noise_floor_db + alpha * level
            self._calibrated_frames += 1

        events.append(
            VadEvent(
                kind="level",
                level_db=level,
                noise_floor_db=self._noise_floor_db,
                speech=is_speech,
            )
        )

        if self.state == VadState.IDLE:
            self._pre_roll.append(frame)
            if is_speech:
                self.state = VadState.SPEECH
                self._buffer = list(self._pre_roll)
                self._speech_ms = len(self._buffer) * cfg.frame_ms
                self._voiced_ms = cfg.frame_ms
                self._silence_ms = 0
                self._hangover_ms = cfg.hangover_ms
                self._since_partial_ms = 0
                events.append(VadEvent(kind="speech_start", level_db=level))
            return events

        # In SPEECH or TRAILING: keep buffering everything, including the
        # silence, so the utterance handed to the ASR is contiguous.
        self._buffer.append(frame)
        self._speech_ms += cfg.frame_ms
        self._since_partial_ms += cfg.frame_ms

        if is_speech:
            self.state = VadState.SPEECH
            self._voiced_ms += cfg.frame_ms
            self._silence_ms = 0
            self._hangover_ms = cfg.hangover_ms
        else:
            if self._hangover_ms > 0:
                self._hangover_ms -= cfg.frame_ms
            else:
                self.state = VadState.TRAILING
                self._silence_ms += cfg.frame_ms

        if (
            cfg.partial_results
            # ``is_speech`` as well as the SPEECH state: the hangover keeps the
            # state machine in SPEECH for a moment after the voice stops, and
            # firing a partial there spends a whole inference pass on silence
            # while delaying the final result.
            and is_speech
            and self.state == VadState.SPEECH
            and self._since_partial_ms >= cfg.partial_interval_ms
            and self._voiced_ms >= cfg.min_utterance_ms
        ):
            self._since_partial_ms = 0
            events.append(
                VadEvent(
                    kind="partial",
                    audio=np.concatenate(self._buffer),
                    duration_ms=self._speech_ms,
                    level_db=level,
                )
            )

        ended = self._silence_ms >= cfg.silence_timeout_ms
        too_long = self._speech_ms >= cfg.max_utterance_ms
        if ended or too_long:
            if self._voiced_ms >= cfg.min_utterance_ms:
                events.append(self._emit_utterance())
            else:
                self._start_idle()
        return events

    def _zero_crossing_ok(self, frame: np.ndarray) -> bool:
        """Reject broadband clicks that are loud but not voiced.

        Speech sits well below the zero-crossing rate of a keyboard tap or a
        chair scrape, so this filters the most common false triggers in a
        classroom without touching real speech.
        """
        if frame.size < 2:
            return True
        crossings = int(np.count_nonzero(np.diff(np.signbit(frame))))
        rate = crossings / float(frame.size)
        return bool(rate < 0.45)

    def _emit_utterance(self) -> VadEvent:
        audio = np.concatenate(self._buffer) if self._buffer else np.zeros(0, np.float32)
        duration = self._speech_ms
        self._start_idle()
        return VadEvent(kind="utterance", audio=audio, duration_ms=duration)

    def _start_idle(self) -> None:
        self.state = VadState.IDLE
        self._buffer = []
        self._pre_roll.clear()
        self._speech_ms = 0
        self._voiced_ms = 0
        self._silence_ms = 0
        self._hangover_ms = 0
        self._since_partial_ms = 0


def pcm16_to_float32(data: bytes) -> np.ndarray:
    """Convert little-endian 16-bit PCM (what the browser sends) to float32."""
    if not data:
        return np.zeros(0, dtype=np.float32)
    ints = np.frombuffer(data, dtype="<i2")
    return (ints.astype(np.float32) / 32768.0).copy()


def float32_to_pcm16(audio: np.ndarray) -> bytes:
    clipped = np.clip(audio, -1.0, 1.0)
    return (clipped * 32767.0).astype("<i2").tobytes()
