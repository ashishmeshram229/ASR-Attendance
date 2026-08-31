"""The live audio path: PCM in over a WebSocket, recognition events out.

This is the route production actually uses, so it gets tested with real audio
frames driving the real endpointer -- only the acoustic model is swapped for
the deterministic mock.
"""

from __future__ import annotations

import numpy as np

from app.api.deps import AppContext
from app.asr.engines import MockEngine
from app.asr.vad import float32_to_pcm16


def _tone(ms: int, sample_rate: int = 16000, amplitude: float = 0.35) -> bytes:
    n = int(sample_rate * ms / 1000)
    t = np.arange(n) / sample_rate
    signal = amplitude * np.sin(2 * np.pi * 160 * t)
    return float32_to_pcm16(signal.astype(np.float32))


def _silence(ms: int, sample_rate: int = 16000) -> bytes:
    return float32_to_pcm16(np.zeros(int(sample_rate * ms / 1000), dtype=np.float32))


def _drain(ws, want: str, limit: int = 400):
    """Read events until one of type ``want`` arrives."""
    for _ in range(limit):
        message = ws.receive_json()
        if message.get("type") == want:
            return message
    raise AssertionError(f"never received a {want!r} event")


def test_websocket_handshake_reports_engine(client, ctx: AppContext, session: int) -> None:
    ctx.engines.set_engine(MockEngine(script=[]))
    with client.websocket_connect(f"/ws/listen?session_id={session}") as ws:
        ready = _drain(ws, "ready")
        assert ready["asr"]["engine"] == "mock"
        assert ready["sample_rate"] == 16000


def test_roster_prompt_is_sent_to_the_engine(client, ctx: AppContext, session: int) -> None:
    """The decoder must actually receive the roster bias, not just build it."""
    engine = MockEngine(script=["DA26M001"])
    ctx.engines.set_engine(engine)

    with client.websocket_connect(f"/ws/listen?session_id={session}") as ws:
        ready = _drain(ws, "ready")
        assert ready["prompt_active"] is True
        ws.send_bytes(_silence(400))
        ws.send_bytes(_tone(900))
        ws.send_bytes(_silence(1000))
        _drain(ws, "recognition")

    assert engine.last_prompt is not None
    assert "DA26M" in engine.last_prompt


def test_speech_produces_a_recognition_and_marks_attendance(
    client, ctx: AppContext, session: int
) -> None:
    ctx.engines.set_engine(
        MockEngine(script=["D A two six M zero zero one"], latency_ms=1)
    )

    with client.websocket_connect(f"/ws/listen?session_id={session}") as ws:
        _drain(ws, "ready")
        ws.send_bytes(_silence(400))
        ws.send_bytes(_tone(900))
        ws.send_bytes(_silence(1000))

        event = _drain(ws, "recognition")

    result = event["result"]
    assert result["candidate"]["roll_number"] == "DA26M001"
    assert result["marked"] is True
    assert ctx.attendance_repo.present_set(session) == {"DA26M001"}


def test_partial_results_can_be_enabled(client, ctx: AppContext, session: int) -> None:
    """Partials are off by default but must still work when switched on.

    Note that each partial costs its own inference pass -- the mock needs two
    scripted transcripts for one utterance, which is exactly the cost that
    makes partials a poor default for short identifiers.
    """
    ctx.settings.partial_results = True
    ctx.settings.partial_interval_ms = 400
    ctx.engines.set_engine(
        MockEngine(script=["D A two six", "D A two six M zero zero one"], latency_ms=1)
    )

    with client.websocket_connect(f"/ws/listen?session_id={session}") as ws:
        _drain(ws, "ready")
        ws.send_bytes(_silence(400))
        # 700 ms of speech at a 400 ms partial interval yields exactly one
        # partial before the detector enters its trailing state.
        ws.send_bytes(_tone(700))
        partial = _drain(ws, "partial")
        assert partial["transcript"] == "D A two six"

        ws.send_bytes(_silence(1000))
        final = _drain(ws, "recognition")

    assert final["result"]["candidate"]["roll_number"] == "DA26M001"


def test_transcription_does_not_block_the_receive_loop(
    client, ctx: AppContext, session: int
) -> None:
    """Reading a register back-to-back must not stall audio intake.

    The regression this guards: transcribing inline inside the receive loop
    stops the server reading frames for the whole inference, so the level meter
    freezes and audio backs up exactly when the user is going fastest.  With a
    slow engine and three utterances sent without pause, all three must still be
    recognised and marked, and a ``processing`` event must arrive before the
    first answer.
    """
    ctx.engines.set_engine(
        MockEngine(
            script=["DA26M001", "DA26M002", "DA26M003"],
            latency_ms=120,  # slow enough that inline handling would stall
        )
    )

    with client.websocket_connect(f"/ws/listen?session_id={session}") as ws:
        _drain(ws, "ready")
        for _ in range(3):
            ws.send_bytes(_silence(300))
            ws.send_bytes(_tone(700))
            ws.send_bytes(_silence(900))

        assert _drain(ws, "processing")["type"] == "processing"

        marked = []
        for _ in range(3):
            event = _drain(ws, "recognition")
            candidate = event["result"].get("candidate")
            if candidate:
                marked.append(candidate["roll_number"])

    assert marked == ["DA26M001", "DA26M002", "DA26M003"]
    assert ctx.attendance_repo.present_set(session) == {
        "DA26M001", "DA26M002", "DA26M003"
    }


def test_recognition_reports_end_to_end_latency_and_queue_depth(
    client, ctx: AppContext, session: int
) -> None:
    ctx.engines.set_engine(MockEngine(script=["DA26M001"], latency_ms=1))
    with client.websocket_connect(f"/ws/listen?session_id={session}") as ws:
        _drain(ws, "ready")
        ws.send_bytes(_silence(400))
        ws.send_bytes(_tone(900))
        ws.send_bytes(_silence(900))
        event = _drain(ws, "recognition")

    # The number the user actually feels: end of speech to answer on screen.
    assert event["total_latency_ms"] >= 0
    assert event["queued"] == 0


def test_level_events_drive_the_meter(client, ctx: AppContext, session: int) -> None:
    ctx.engines.set_engine(MockEngine(script=[""]))
    with client.websocket_connect(f"/ws/listen?session_id={session}") as ws:
        _drain(ws, "ready")
        ws.send_bytes(_tone(400))
        level = _drain(ws, "level")
        assert "db" in level
        assert "noise_floor_db" in level
        assert isinstance(level["speech"], bool)


def test_silence_alone_marks_nobody(client, ctx: AppContext, session: int) -> None:
    ctx.engines.set_engine(MockEngine(script=["DA26M001"]))
    with client.websocket_connect(f"/ws/listen?session_id={session}") as ws:
        _drain(ws, "ready")
        for _ in range(6):
            ws.send_bytes(_silence(300))
        ws.send_json({"action": "stop"})
        _drain(ws, "listening")

    assert ctx.attendance_repo.present_set(session) == set()


def test_configure_updates_endpointing_live(client, ctx: AppContext, session: int) -> None:
    ctx.engines.set_engine(MockEngine(script=[""]))
    with client.websocket_connect(f"/ws/listen?session_id={session}") as ws:
        _drain(ws, "ready")
        ws.send_json({"action": "configure", "silence_timeout_ms": 1200})
        assert _drain(ws, "configured")["type"] == "configured"


def test_unintelligible_audio_yields_an_empty_decision(
    client, ctx: AppContext, session: int
) -> None:
    """A blank transcript must not become a guess."""
    ctx.engines.set_engine(MockEngine(script=[""], latency_ms=1))
    with client.websocket_connect(f"/ws/listen?session_id={session}") as ws:
        _drain(ws, "ready")
        ws.send_bytes(_silence(400))
        ws.send_bytes(_tone(900))
        ws.send_bytes(_silence(1000))
        event = _drain(ws, "recognition")

    assert event["result"]["decision"] == "empty"
    assert event["result"]["marked"] is False
    assert ctx.attendance_repo.present_set(session) == set()
