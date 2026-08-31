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
``processing``, ``partial``, ``recognition`` and ``error``.

Why there is a queue
--------------------
The obvious implementation transcribes inline, inside the receive loop.  That is
wrong for the way this application is actually used.  Reading a class register
means speaking continuously, and an inline ``await transcribe(...)`` stops the
loop calling ``websocket.receive()`` for the whole inference -- a second or more
during which incoming audio backs up in the socket buffer and the level meter
freezes.  Nothing is lost (the detector is driven by samples, not wall-clock),
but the application looks hung exactly when the user is going fastest.

So the receive loop only ever does cheap work: read frames, run the endpointer,
push finished utterances onto a queue.  A separate worker task drains that queue
and transcribes.  Audio keeps flowing, the meter keeps moving, and the user can
keep reading while earlier utterances are still being recognised.  The queue
depth is reported to the UI so the backlog is visible rather than mysterious.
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
#: Beyond this many unprocessed utterances the user is speaking faster than the
#: machine can transcribe.  We keep accepting them (dropping a student's roll
#: number is unacceptable) but warn, so the backlog is not a silent surprise.
QUEUE_WARN_DEPTH = 3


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

    # Unbounded on purpose: back-pressure here would mean discarding a student's
    # roll number, which is never the right trade.
    queue: asyncio.Queue = asyncio.Queue()
    send_lock = asyncio.Lock()

    async def send(payload: dict) -> None:
        """Serialise sends: the worker and the receive loop share one socket."""
        async with send_lock:
            await websocket.send_json(payload)

    if not ctx.engines.ensure_loaded():
        await send(
            {
                "type": "error",
                "code": "asr_unavailable",
                "message": (
                    "Speech recognition is not available. Manual entry still works."
                ),
                "detail": ctx.engines.load_error,
            }
        )

    await send(
        {
            "type": "ready",
            "asr": ctx.engines.status(),
            "prompt_active": bool(state.prompt),
            "sample_rate": ctx.settings.sample_rate,
        }
    )

    async def handle_utterance(
        audio: np.ndarray, duration_ms: int, partial: bool, queued_at: float
    ) -> None:
        started = time.perf_counter()
        try:
            transcription = await loop.run_in_executor(None, state.transcribe, audio)
        except Exception as exc:  # pragma: no cover - engine-specific
            log.exception("Transcription failed")
            await send(
                {"type": "error", "code": "transcribe_failed", "message": str(exc)}
            )
            return

        if partial:
            await send(
                {
                    "type": "partial",
                    "transcript": transcription.text,
                    "duration_ms": duration_ms,
                }
            )
            return

        if not transcription.text.strip():
            await send(
                {
                    "type": "recognition",
                    "result": _empty_result(duration_ms).model_dump(mode="json"),
                    "queued": queue.qsize(),
                }
            )
            return

        audio_path = state.store_audio(audio)
        asr_ms = int((time.perf_counter() - started) * 1000)

        if state.group_id is None:
            await send(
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
                latency_ms=asr_ms,
                asr_engine=transcription.engine,
                asr_model=transcription.model,
                audio_path=audio_path,
            ),
        )
        await send(
            {
                "type": "recognition",
                "result": result.model_dump(mode="json"),
                "audio_duration_ms": duration_ms,
                "asr_latency_ms": transcription.latency_ms,
                # Wall-clock from end-of-speech to answer -- the number the user
                # actually experiences, as opposed to inference time alone.
                "total_latency_ms": int((time.perf_counter() - queued_at) * 1000),
                "queued": queue.qsize(),
            }
        )

    async def worker() -> None:
        """Drain the utterance queue, one inference at a time, in order."""
        while True:
            item = await queue.get()
            if item is None:  # shutdown sentinel
                queue.task_done()
                return
            audio, duration_ms, partial, queued_at = item
            try:
                if not partial:
                    await send(
                        {
                            "type": "processing",
                            "duration_ms": duration_ms,
                            "queued": queue.qsize(),
                        }
                    )
                await handle_utterance(audio, duration_ms, partial, queued_at)
            except Exception:  # pragma: no cover - worker must never die
                log.exception("Utterance worker failed")
            finally:
                queue.task_done()

    worker_task = asyncio.create_task(worker(), name="asr-worker")

    def enqueue(audio: np.ndarray, duration_ms: int, partial: bool) -> None:
        queue.put_nowait((audio, duration_ms, partial, time.perf_counter()))

    try:
        while True:
            message = await websocket.receive()

            if message.get("type") == "websocket.disconnect":
                break

            if (payload := message.get("bytes")) is not None:
                if not state.listening:
                    continue
                # Everything in here is cheap.  Inference happens in the worker.
                for event in state.vad.push(pcm16_to_float32(payload)):
                    if event.kind == "level":
                        now = time.monotonic()
                        if now - state.last_level_sent >= LEVEL_INTERVAL_S:
                            state.last_level_sent = now
                            await send(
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
                        await send({"type": "speech_start"})
                    elif event.kind == "partial" and event.audio is not None:
                        enqueue(event.audio, event.duration_ms, True)
                    elif event.kind == "utterance" and event.audio is not None:
                        enqueue(event.audio, event.duration_ms, False)
                        depth = queue.qsize()
                        if depth >= QUEUE_WARN_DEPTH:
                            await send({"type": "backlog", "queued": depth})

            elif (text := message.get("text")) is not None:
                await _handle_control(websocket, state, text, enqueue, send, queue)

    except WebSocketDisconnect:
        pass
    except Exception:  # pragma: no cover - transport-level
        log.exception("WebSocket error")
    finally:
        queue.put_nowait(None)
        try:
            await asyncio.wait_for(worker_task, timeout=5.0)
        except (asyncio.TimeoutError, asyncio.CancelledError):  # pragma: no cover
            worker_task.cancel()
        try:
            await websocket.close()
        except RuntimeError:
            pass


async def _handle_control(
    websocket: WebSocket,
    state: ListenSession,
    text: str,
    enqueue,
    send,
    queue: asyncio.Queue,
) -> None:
    try:
        command = json.loads(text)
    except json.JSONDecodeError:
        return

    action = command.get("action")

    if action == "start":
        state.listening = True
        state.vad.reset()
        await send({"type": "listening", "listening": True})

    elif action in ("pause", "stop"):
        state.listening = False
        event = state.vad.flush()
        if event is not None and event.audio is not None:
            enqueue(event.audio, event.duration_ms, False)
        await send({"type": "listening", "listening": False})

    elif action == "flush":
        event = state.vad.flush()
        if event is not None and event.audio is not None:
            enqueue(event.audio, event.duration_ms, False)

    elif action == "configure":
        state.vad.configure(
            silence_timeout_ms=command.get("silence_timeout_ms"),
            threshold_db=command.get("vad_threshold_db"),
            sensitivity=command.get("vad_sensitivity"),
            min_utterance_ms=command.get("min_utterance_ms"),
            max_utterance_ms=command.get("max_utterance_ms"),
            partial_results=command.get("partial_results"),
        )
        await send({"type": "configured"})

    elif action == "session":
        state.session_id = command.get("session_id")
        state.group_id = (
            state.ctx.group_for_session(state.session_id)
            if state.session_id is not None
            else None
        )
        state.prompt = state._build_prompt()
        await send({"type": "session", "session_id": state.session_id})


def _empty_result(duration_ms: int) -> RecognitionResult:
    return RecognitionResult(
        recognition_id=str(uuid.uuid4()),
        decision="empty",
        reason="Nothing intelligible was heard",
        latency_ms=duration_ms,
    )
