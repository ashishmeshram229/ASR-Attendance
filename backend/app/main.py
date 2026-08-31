"""FastAPI application entry point.

Serves both the API and the built frontend from one origin and one port, so the
user opens a single URL and there is no CORS configuration to get wrong.
"""

from __future__ import annotations

import logging
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.audio_ws import ws_router
from app.api.calibration import calibration_router
from app.api.deps import AppContext, get_context, set_context
from app.api.routes import router
from app.config import get_platform, get_settings

log = logging.getLogger(__name__)


def configure_logging(level: str = "INFO") -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s  %(levelname)-7s %(name)s  %(message)s",
        datefmt="%H:%M:%S",
    )
    logging.getLogger("multipart").setLevel(logging.WARNING)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    configure_logging(settings.log_level)

    context = AppContext(settings=settings, platform_info=get_platform())
    set_context(context)

    log.info("Database  : %s", settings.db_path)
    log.info("Platform  : %s", context.platform.chip)

    # Load the ASR model in the background so the UI is usable immediately.
    # A cold Whisper load takes several seconds and there is no reason for the
    # roster and manual entry to wait for it.
    def _preload() -> None:
        if context.engines.ensure_loaded():
            status = context.engines.status()
            log.info(
                "ASR       : %s (%s) via %s",
                status["engine"], status["model"], status["acceleration"],
            )
        else:
            log.warning(
                "ASR       : unavailable (%s) -- manual entry still works",
                context.engines.load_error,
            )

    threading.Thread(target=_preload, name="asr-preload", daemon=True).start()

    yield
    context.shutdown()


def create_app() -> FastAPI:
    settings = get_settings()

    app = FastAPI(
        title="Voice Attendance",
        description="Local, offline attendance by spoken roll number",
        version="1.0.0",
        lifespan=lifespan,
    )

    # Only needed for `npm run dev`, where Vite serves on another port.
    if settings.dev_mode:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    app.include_router(router)
    app.include_router(calibration_router)
    app.include_router(ws_router)

    _mount_frontend(app, settings.frontend_dist)
    return app


def _mount_frontend(app: FastAPI, dist: Path) -> None:
    dist = Path(dist)
    assets = dist / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=assets), name="assets")

    index = dist / "index.html"

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa(full_path: str):
        """Serve the SPA, falling back to a helpful message if it isn't built."""
        if full_path.startswith(("api/", "ws/")):
            return JSONResponse({"detail": "Not found"}, status_code=404)

        candidate = dist / full_path
        if full_path and candidate.is_file():
            return FileResponse(candidate)
        if index.is_file():
            return FileResponse(index)
        return JSONResponse(
            {
                "detail": "Frontend has not been built",
                "fix": "Run ./setup.sh, or `cd frontend && npm run build`",
                "api_docs": "/docs",
            },
            status_code=503,
        )


app = create_app()
