"""Shared test fixtures.

Every test runs against a throwaway SQLite file and a synthetic roster shaped
like the real one (``LLDDLDDD``, multiple prefix families), so the positional
profile has something realistic to learn from.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import List, Tuple

import pytest

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.api.deps import AppContext, set_context  # noqa: E402
from app.config import PlatformInfo, Settings  # noqa: E402
from app.database.db import Database  # noqa: E402

#: Mirrors the shape of the real roster: two letters, two digits, a letter,
#: three digits, drawn from several prefix families.
PREFIXES = ["DA26M", "DA26C", "EE25S", "CE23S", "MM23B", "ED23D", "MA25H"]


def synthetic_roster(per_prefix: int = 12) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    for prefix in PREFIXES:
        for i in range(1, per_prefix + 1):
            roll = f"{prefix}{i:03d}"
            out.append((roll, f"Student {roll[-3:]} {prefix[:2]}"))
    return out


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        data_dir=tmp_path / "data",
        model_dir=tmp_path / "models",
        database_path=tmp_path / "test.db",
        frontend_dist=tmp_path / "dist",
        asr_engine="mock",
        store_raw_audio=False,
    )


@pytest.fixture
def db(settings: Settings) -> Database:
    settings.ensure_dirs()
    database = Database(settings.db_path)
    database.initialize()
    yield database
    database.close()


@pytest.fixture
def ctx(settings: Settings, db: Database) -> AppContext:
    context = AppContext(settings=settings, platform_info=PlatformInfo(), db=db)
    set_context(context)
    return context


@pytest.fixture
def roster(ctx: AppContext) -> int:
    """A populated roster group; returns its id."""
    group_id = ctx.roster_repo.create_group("Test Class")
    ctx.roster_repo.add_students(group_id, synthetic_roster())
    ctx.recognition_service.invalidate_profile()
    return group_id


@pytest.fixture
def session(ctx: AppContext, roster: int) -> int:
    return ctx.session_repo.create("Test Session", roster)


@pytest.fixture
def client(ctx: AppContext):
    from fastapi.testclient import TestClient

    from app.main import create_app

    app = create_app()
    # The app's lifespan would build a *second* context against the real data
    # directory; the fixture context is the one the tests set up, so keep it.
    app.router.lifespan_context = _noop_lifespan
    with TestClient(app) as test_client:
        set_context(ctx)
        yield test_client


from contextlib import asynccontextmanager  # noqa: E402


@asynccontextmanager
async def _noop_lifespan(app):
    yield
