"""Shared application context.

A single container built once at start-up and handed to the routers.  With one
user and one process this is simpler and easier to test than a DI framework,
and it keeps the wiring visible in one place.
"""

from __future__ import annotations

import logging
from typing import Optional

from app.asr.registry import EngineManager
from app.config import PlatformInfo, Settings, get_platform, get_settings
from app.database.db import Database, init_database
from app.database.repo import (
    AttendanceRepo,
    PersonalizationRepo,
    RosterRepo,
    SessionRepo,
    SettingsRepo,
)
from app.services.recognition_service import RecognitionService
from app.services.roster_service import RosterService
from app.services.session_service import SessionService

log = logging.getLogger(__name__)


class AppContext:
    """Everything the API needs, assembled once."""

    def __init__(
        self,
        settings: Optional[Settings] = None,
        platform_info: Optional[PlatformInfo] = None,
        db: Optional[Database] = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.platform = platform_info or get_platform()
        self.db = db or init_database(self.settings.db_path)

        self.roster_repo = RosterRepo(self.db)
        self.session_repo = SessionRepo(self.db)
        self.attendance_repo = AttendanceRepo(self.db)
        self.personalization_repo = PersonalizationRepo(self.db)
        self.settings_repo = SettingsRepo(self.db)

        self.roster_service = RosterService(self.roster_repo, self.settings)
        self.session_service = SessionService(
            session_repo=self.session_repo,
            attendance_repo=self.attendance_repo,
            roster_service=self.roster_service,
        )
        self.recognition_service = RecognitionService(
            settings=self.settings,
            roster_service=self.roster_service,
            attendance_repo=self.attendance_repo,
            personalization_repo=self.personalization_repo,
        )
        self.engines = EngineManager(self.settings, self.platform)

        self.apply_persisted_settings()

    # ------------------------------------------------------------ settings --
    def apply_persisted_settings(self) -> None:
        """Overlay any settings the user changed in the UI onto the config."""
        stored = self.settings_repo.all()
        for key, value in stored.items():
            if hasattr(self.settings, key):
                try:
                    setattr(self.settings, key, value)
                except Exception:  # pragma: no cover - validation guard
                    log.warning("Ignoring stored setting %s=%r", key, value)

    def update_settings(self, patch: dict) -> dict:
        clean = {k: v for k, v in patch.items() if v is not None and hasattr(self.settings, k)}
        for key, value in clean.items():
            setattr(self.settings, key, value)
        self.settings_repo.set_many(clean)
        if "asr_model_size" in clean or "asr_engine" in clean:
            self.engines.reload()
        self.recognition_service.invalidate_profile()
        return clean

    # ------------------------------------------------------------- helpers --
    def group_for_session(self, session_id: int) -> Optional[int]:
        session = self.session_repo.get(session_id)
        return session.roster_group_id if session else None

    def shutdown(self) -> None:
        self.db.close()


_context: Optional[AppContext] = None


def set_context(context: AppContext) -> None:
    global _context
    _context = context


def get_context() -> AppContext:
    if _context is None:  # pragma: no cover - guarded by app start-up
        raise RuntimeError("Application context is not initialised")
    return _context
