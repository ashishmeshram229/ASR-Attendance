"""Engine selection and lifecycle.

``auto`` resolution order:

1. **mlx-whisper** when MLX is importable, which in practice means macOS on
   Apple Silicon.  On an M4 this runs Whisper on the GPU through Metal with
   unified memory -- no host-to-device copy per utterance, which matters a
   great deal when utterances are under two seconds and the fixed overhead
   would otherwise dominate.
2. **faster-whisper** otherwise.  CTranslate2 int8 on CPU: portable,
   dependency-light, and fast enough for short utterances.
3. **mock** if neither is installed, so the application still starts and the
   manual-entry path (section 16) remains fully usable.

That last point is deliberate.  A missing model must degrade the app to
"typing works", never to "the app will not boot".
"""

from __future__ import annotations

import importlib.util
import logging
import threading
from pathlib import Path
from typing import Dict, List, Optional

from app.asr.base import ASREngine, MODEL_OPTIONS
from app.asr.engines import FasterWhisperEngine, MLXWhisperEngine, MockEngine
from app.config import PlatformInfo, Settings

log = logging.getLogger(__name__)


def module_available(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):  # pragma: no cover - defensive
        return False


def available_engines() -> Dict[str, bool]:
    return {
        "mlx-whisper": module_available("mlx_whisper"),
        "faster-whisper": module_available("faster_whisper"),
        "mock": True,
    }


def resolve_engine_name(requested: str, platform_info: PlatformInfo) -> str:
    """Turn ``auto`` (or an unavailable choice) into a concrete engine name."""
    available = available_engines()

    if requested != "auto":
        if available.get(requested):
            return requested
        log.warning("Requested ASR engine %r is not installed; falling back", requested)

    if platform_info.is_apple_silicon and available["mlx-whisper"]:
        return "mlx-whisper"
    if available["faster-whisper"]:
        return "faster-whisper"
    if available["mlx-whisper"]:
        return "mlx-whisper"
    return "mock"


class EngineManager:
    """Owns the active engine and serialises access to it.

    Whisper backends are not thread-safe and, more importantly, running two
    inferences at once on a laptop just makes both slower.  A single lock keeps
    latency predictable, which matters more here than throughput -- there is
    only ever one person speaking.
    """

    def __init__(self, settings: Settings, platform_info: PlatformInfo) -> None:
        self.settings = settings
        self.platform = platform_info
        self._engine: Optional[ASREngine] = None
        self._lock = threading.Lock()
        self._load_error: Optional[str] = None

    @property
    def lock(self) -> threading.Lock:
        return self._lock

    @property
    def load_error(self) -> Optional[str]:
        return self._load_error

    def build(self, engine_name: Optional[str] = None) -> ASREngine:
        name = resolve_engine_name(
            engine_name or self.settings.asr_engine, self.platform
        )
        size = self.settings.asr_model_size
        language = self.settings.asr_language
        model_dir = Path(self.settings.model_dir)

        if name == "mlx-whisper":
            return MLXWhisperEngine(size, language, model_dir)
        if name == "faster-whisper":
            return FasterWhisperEngine(size, language, model_dir)
        return MockEngine(size, language)

    def get(self) -> ASREngine:
        if self._engine is None:
            self._engine = self.build()
        return self._engine

    def set_engine(self, engine: ASREngine) -> None:
        """Inject an engine directly -- used by the tests and the benchmarks."""
        self._engine = engine
        self._load_error = None

    def ensure_loaded(self, *, warmup: bool = True) -> bool:
        engine = self.get()
        if engine.loaded:
            return True
        try:
            with self._lock:
                engine.load()
                if warmup:
                    engine.warmup(self.settings.sample_rate)
            self._load_error = None
            return True
        except Exception as exc:  # pragma: no cover - depends on local install
            self._load_error = f"{type(exc).__name__}: {exc}"
            log.error("Could not load ASR engine: %s", self._load_error)
            return False

    def reload(self, engine_name: Optional[str] = None) -> bool:
        if self._engine is not None:
            self._engine.unload()
        self._engine = self.build(engine_name)
        return self.ensure_loaded()

    def status(self) -> Dict:
        engine = self.get()
        return {
            "engine": engine.name,
            "model": engine.model_id,
            "model_size": self.settings.asr_model_size,
            "loaded": engine.loaded,
            "error": self._load_error,
            "available": available_engines(),
            "platform": self.platform.to_json(),
            "acceleration": self.acceleration_label(engine.name),
        }

    def acceleration_label(self, engine_name: str) -> str:
        if engine_name == "mlx-whisper":
            return "Apple GPU (Metal / MLX, unified memory)"
        if engine_name == "faster-whisper":
            return "CPU (CTranslate2 int8)"
        return "None (mock engine)"

    @staticmethod
    def model_options() -> List[Dict]:
        return [
            {
                "size": m.size,
                "label": m.label,
                "download_mb": m.approx_download_mb,
                "ram_mb": m.approx_ram_mb,
                "speed": m.speed,
                "accuracy": m.accuracy,
                "recommended": m.recommended,
            }
            for m in MODEL_OPTIONS
        ]
