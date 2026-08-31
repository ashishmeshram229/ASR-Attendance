"""Live audio WebSocket.

Protocol
--------
The browser opens ``/ws/listen?session_id=N`` and then sends:

* **binary frames** -- little-endian 16-bit mono PCM at the configured sample
  rate.  Raw PCM rather than an encoded format keeps the server side free of
  codec dependencies and the latency floor at essentially zero.
* **text frames** -- small JSON control messages (``start``, ``pause``,
  ``flush``, ``configure``).

The server replies with JSON events: ``level`` (for the meter), ``speech_start``,
``partial``, ``recognition`` and ``error``.

Transcription runs in a worker thread so a 300 ms Whisper call never blocks the
event loop -- otherwise the level meter would stutter every time the user
finished speaking, which reads as the app freezing.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from pathlib import Path
from typing import Optional

import numpy as np
from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect

from app.api.deps import AppContext, get_context
from app.asr.prompt import build_prompt
from app.asr.vad import VadConfig, VoiceActivityDetector, pcm16_to_float32
from app.core.models import RecognitionResult

log = logging.getLogger(__name__)
ws_router = APIRouter()

#: Level events are frequent; throttle them so the socket carries recognition
#: results promptly instead of thousands of meter updates.
LEVEL_INTERVAL_S = 0.1


class ListenSession:
    """Per-connection state for one listening session."""

    def __init__(self, ctx: AppContext, session_id: Optional[int]) -> None:
        self.ctx = ctx
        self.session_id = session_id
        self.group_id = (
            ctx.group_for_session(session_id) if session_id is not None else None
        )
        s = ctx.settings
        self.vad = VoiceActivityDetector(
            VadConfig(
                sample_rate=s.sample_rate,
                threshold_db=s.vad_threshold_db,
                sensitivity=s.vad_sensitivity,
                silence_timeout_ms=s.silence_timeout_ms,
                min_utterance_ms=s.min_utterance_ms,
                max_utterance_ms=s.max_utterance_ms,
                partial_results=s.partial_results,
                partial_interval_ms=s.partial_interval_ms,
            )
        )
        self.listening = True
        self.last_level_sent = 0.0
        self.prompt = self._build_prompt()
        self.last_audio: Optional[np.ndarray] = None

    def _build_prompt(self) -> Optional[str]:
        if self.group_id is None or not self.ctx.settings.asr_use_roster_prompt:
            return None
        rolls = self.ctx.roster_service.rolls(self.group_id)
        return build_prompt(
            rolls, max_entries=self.ctx.settings.asr_prompt_max_entries
        )

    # -- transcription -----------------------------------------------------
    def transcribe(self, audio: np.ndarray):
        engine = self.ctx.engines.get()
        with self.ctx.engines.lock:
            return engine.transcribe(
                audio,
                sample_rate=self.ctx.settings.sample_rate,
                prompt=self.prompt,
                beam_size=self.ctx.settings.asr_beam_size,
                temperature=self.ctx.settings.asr_temperature,
            )

    def store_audio(self, audio: np.ndarray) -> Optional[str]:
        """Persist an utterance only when the user has opted in (section 22)."""
        if not self.ctx.settings.store_raw_audio:
            return None
        import wave

        directory = Path(self.ctx.settings.audio_dir)
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"utt_{uuid.uuid4().hex[:12]}.wav"
        with wave.open(str(path), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(self.ctx.settings.sample_rate)
            wav.writeframes((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())
        return str(path)


@ws_router.websocket("/ws/listen")
async def listen(websocket: WebSocket, session_id: Optional[int] = Query(None)) -> None:
    await websocket.accept()
    ctx = get_context()
    state = ListenSession(ctx, session_id)
    loop = asyncio.get_running_loop()

    if not ctx.engines.ensure_loaded():
        await websocket.send_json(
            {
                "type": "error",
                "code": "asr_unavailable",
                "message": (
                    "Speech recognition is not available. "
                    "Manual entry still works."
                ),
                "detail": ctx.engines.load_error,
            }
        )

    await websocket.send_json(
        {
            "type": "ready",
            "asr": ctx.engines.status(),
            "prompt_active": bool(state.prompt),
            "sample_rate": ctx.settings.sample_rate,
        }
    )

    async def handle_utterance(audio: np.ndarray, duration_ms: int, partial: bool) -> None:
        started = time.perf_counter()
        try:
            transcription = await loop.run_in_executor(None, state.transcribe, audio)
        except Exception as exc:  # pragma: no cover - engine-specific
            log.exception("Transcription failed")
            await websocket.send_json(
                {"type": "error", "code": "transcribe_failed", "message": str(exc)}
            )
            return

        if partial:
            await websocket.send_json(
                {
                    "type": "partial",
                    "transcript": transcription.text,
                    "duration_ms": duration_ms,
                }
            )
            return

        if not transcription.text.strip():
            await websocket.send_json(
                {"type": "recognition", "result": _empty_result(duration_ms).model_dump(mode="json")}
            )
            return

        audio_path = state.store_audio(audio)
        latency_ms = int((time.perf_counter() - started) * 1000)

        if state.group_id is None:
            await websocket.send_json(
                {
                    "type": "error",
                    "code": "no_session",
                    "message": "Start a session before speaking",
                    "transcript": transcription.text,
                }
            )
            return

        result = await loop.run_in_executor(
            None,
            lambda: ctx.recognition_service.recognize(
                transcription.text,
                session_id=state.session_id,
                group_id=state.group_id,
                asr_confidence=transcription.confidence,
                latency_ms=latency_ms,
                asr_engine=transcription.engine,
                asr_model=transcription.model,
                audio_path=audio_path,
            ),
        )
        await websocket.send_json(
            {
                "type": "recognition",
                "result": result.model_dump(mode="json"),
                "audio_duration_ms": duration_ms,
                "asr_latency_ms": transcription.latency_ms,
            }
        )

    try:
        while True:
            message = await websocket.receive()

            if message.get("type") == "websocket.disconnect":
                break

            if (payload := message.get("bytes")) is not None:
                if not state.listening:
                    continue
                samples = pcm16_to_float32(payload)
                state.last_audio = samples
                for event in state.vad.push(samples):
                    if event.kind == "level":
                        now = time.monotonic()
                        if now - state.last_level_sent >= LEVEL_INTERVAL_S:
                            state.last_level_sent = now
                            await websocket.send_json(
                                {
                                    "type": "level",
                                    "db": round(float(event.level_db), 1),
                                    "noise_floor_db": round(
                                        float(event.noise_floor_db), 1
                                    ),
                                    "speech": bool(event.speech),
                                }
                            )
                    elif event.kind == "speech_start":
                        await websocket.send_json({"type": "speech_start"})
                    elif event.kind == "partial" and event.audio is not None:
                        await handle_utterance(event.audio, event.duration_ms, True)
                    elif event.kind == "utterance" and event.audio is not None:
                        await handle_utterance(event.audio, event.duration_ms, False)

            elif (text := message.get("text")) is not None:
                await _handle_control(websocket, state, text, handle_utterance)

    except WebSocketDisconnect:
        pass
    except Exception:  # pragma: no cover - transport-level
        log.exception("WebSocket error")
    finally:
        try:
            await websocket.close()
        except RuntimeError:
            pass


async def _handle_control(websocket: WebSocket, state: ListenSession, text: str, handle_utterance) -> None:
    try:
        command = json.loads(text)
    except json.JSONDecodeError:
        return

    action = command.get("action")

    if action == "start":
        state.listening = True
        state.vad.reset()
        await websocket.send_json({"type": "listening", "listening": True})

    elif action in ("pause", "stop"):
        state.listening = False
        event = state.vad.flush()
        if event is not None and event.audio is not None:
            await handle_utterance(event.audio, event.duration_ms, False)
        await websocket.send_json({"type": "listening", "listening": False})

    elif action == "flush":
        event = state.vad.flush()
        if event is not None and event.audio is not None:
            await handle_utterance(event.audio, event.duration_ms, False)

    elif action == "configure":
        state.vad.configure(
            silence_timeout_ms=command.get("silence_timeout_ms"),
            threshold_db=command.get("vad_threshold_db"),
            sensitivity=command.get("vad_sensitivity"),
            min_utterance_ms=command.get("min_utterance_ms"),
            max_utterance_ms=command.get("max_utterance_ms"),
            partial_results=command.get("partial_results"),
        )
        await websocket.send_json({"type": "configured"})

    elif action == "session":
        state.session_id = command.get("session_id")
        state.group_id = (
            state.ctx.group_for_session(state.session_id)
            if state.session_id is not None
            else None
        )
        state.prompt = state._build_prompt()
        await websocket.send_json(
            {"type": "session", "session_id": state.session_id}
        )


def _empty_result(duration_ms: int) -> RecognitionResult:
    return RecognitionResult(
        recognition_id=str(uuid.uuid4()),
        decision="empty",
        reason="Nothing intelligible was heard",
        latency_ms=duration_ms,
    )
