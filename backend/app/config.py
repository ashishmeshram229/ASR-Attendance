"""Application configuration.

Every tunable lives here and is overridable through environment variables or a
``.env`` file at the repository root -- section 31 of the specification is
explicit that the user must never have to edit source code to change a
threshold.
"""

from __future__ import annotations

import os
import platform
import sys
from functools import lru_cache
from pathlib import Path
from typing import Literal, Optional

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]

ASREngineName = Literal["auto", "mlx-whisper", "faster-whisper", "mock"]
ModelSize = Literal["tiny", "base", "small", "medium", "large"]


class Settings(BaseSettings):
    """Runtime configuration, read once at start-up."""

    model_config = SettingsConfigDict(
        env_file=(REPO_ROOT / ".env"),
        env_prefix="VA_",
        extra="ignore",
        protected_namespaces=("settings_",),
    )

    # -- server ------------------------------------------------------------
    host: str = "127.0.0.1"
    port: int = 8420
    log_level: str = "INFO"
    dev_mode: bool = False

    # -- storage -----------------------------------------------------------
    data_dir: Path = REPO_ROOT / "data"
    model_dir: Path = REPO_ROOT / "models"
    database_path: Optional[Path] = None
    frontend_dist: Path = REPO_ROOT / "frontend" / "dist"

    # -- roll-number format ------------------------------------------------
    #: Roll-number lengths are **learned from the roster**, not configured.
    #: Real cohorts mix formats -- the sheet this was built against has 243
    #: eight-character entries and one seven-character entry -- so pinning a
    #: single length would reject valid students.  These bounds only decide
    #: what is plausible enough to import at all.
    roll_min_length: int = 4
    roll_max_length: int = 16
    roll_alphabet: str = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"

    # -- ASR ---------------------------------------------------------------
    asr_engine: ASREngineName = "auto"
    asr_model_size: ModelSize = "small"
    asr_language: str = "en"
    #: Whisper decoding temperature.  0.0 is greedy, which is what we want for
    #: a constrained-vocabulary task -- sampling helps prose, not identifiers.
    asr_temperature: float = 0.0
    #: Seed the decoder with roster context so it leans towards real prefixes.
    asr_use_roster_prompt: bool = True
    asr_beam_size: int = 5
    #: Cap on how many roster entries go into the decoder prompt.  Whisper's
    #: prompt window is 224 tokens; overflowing it silently degrades output.
    asr_prompt_max_entries: int = 24

    # -- audio / endpointing -----------------------------------------------
    sample_rate: int = 16000
    #: Trailing silence that ends an utterance, in milliseconds.
    #:
    #: This is dead time on every single roll number, so it is the one latency
    #: cost fully under our control (inference time is not).  400 ms is short
    #: enough to feel immediate when reading a register continuously, and the
    #: 220 ms hangover still absorbs the pauses *inside* a spelled identifier,
    #: giving roughly 620 ms of tolerance for a mid-utterance gap.  Raise it if
    #: you spell slowly and deliberately.
    silence_timeout_ms: int = 400
    #: Speech shorter than this is treated as a cough, not a roll number.
    min_utterance_ms: int = 350
    #: Hard cap so a stuck microphone cannot buffer forever.
    max_utterance_ms: int = 6000
    #: Energy (dBFS) above the adaptive noise floor that counts as speech.
    vad_threshold_db: float = 9.0
    #: Microphone sensitivity multiplier, exposed in the UI.
    vad_sensitivity: float = 1.0
    #: Emit partial transcripts while the user is still speaking.
    #:
    #: Off by default, and that is a considered choice rather than an
    #: oversight.  A partial costs a full inference pass, and inference is
    #: serialised (see ``EngineManager``), so a partial in flight delays the
    #: *final* result -- the one that actually marks attendance.  For
    #: 1-2 second roll numbers the partial would land barely before the real
    #: answer while making that answer slower.  It is worth enabling only with
    #: a fast model on longer utterances.
    partial_results: bool = False
    partial_interval_ms: int = 700

    # -- decision policy ---------------------------------------------------
    auto_confirm_threshold: float = 0.95
    confirm_threshold: float = 0.80
    min_margin: float = 0.25
    auto_confirm_enabled: bool = True
    evidence_temperature: float = 0.5

    # -- privacy -----------------------------------------------------------
    #: Off by default.  Section 22: audio is only ever written to disk when the
    #: user explicitly turns this on, or during calibration which they start.
    store_raw_audio: bool = False
    store_calibration_audio: bool = True

    # -- personalisation ---------------------------------------------------
    personalization_enabled: bool = True
    #: Weight given to a single user correction when updating the confusion
    #: model.  Below 1.0 so a stray mis-click does not rewrite the priors.
    correction_weight: float = 1.0

    @field_validator("data_dir", "model_dir", "frontend_dist", mode="before")
    @classmethod
    def _expand(cls, value):
        return Path(os.path.expanduser(str(value))).resolve()

    @field_validator("confirm_threshold", "auto_confirm_threshold", "min_margin")
    @classmethod
    def _unit_interval(cls, value: float) -> float:
        if not 0.0 <= value <= 1.0:
            raise ValueError("thresholds must be between 0 and 1")
        return value

    # -- derived -----------------------------------------------------------
    @property
    def db_path(self) -> Path:
        return self.database_path or (self.data_dir / "attendance.db")

    @property
    def roster_dir(self) -> Path:
        return self.data_dir / "roster"

    @property
    def sessions_dir(self) -> Path:
        return self.data_dir / "sessions"

    @property
    def audio_dir(self) -> Path:
        return self.data_dir / "audio"

    @property
    def calibration_dir(self) -> Path:
        return self.data_dir / "calibration"

    def ensure_dirs(self) -> None:
        for path in (
            self.data_dir,
            self.model_dir,
            self.roster_dir,
            self.sessions_dir,
            self.calibration_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)
        if self.store_raw_audio:
            self.audio_dir.mkdir(parents=True, exist_ok=True)


class PlatformInfo:
    """Hardware detection, used to pick a sensible ASR backend."""

    def __init__(self) -> None:
        self.system = platform.system()
        self.machine = platform.machine()
        self.python_version = sys.version.split()[0]
        self.is_macos = self.system == "Darwin"
        self.is_apple_silicon = self.is_macos and self.machine in ("arm64", "aarch64")

    @property
    def chip(self) -> str:
        if not self.is_macos:
            return self.machine
        try:  # pragma: no cover - macOS only
            import subprocess

            out = subprocess.run(
                ["sysctl", "-n", "machdep.cpu.brand_string"],
                capture_output=True,
                text=True,
                timeout=2,
            )
            return out.stdout.strip() or self.machine
        except Exception:
            return self.machine

    def to_json(self) -> dict:
        return {
            "system": self.system,
            "machine": self.machine,
            "chip": self.chip,
            "python": self.python_version,
            "apple_silicon": self.is_apple_silicon,
        }


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    settings = Settings()
    settings.ensure_dirs()
    return settings


@lru_cache(maxsize=1)
def get_platform() -> PlatformInfo:
    return PlatformInfo()
