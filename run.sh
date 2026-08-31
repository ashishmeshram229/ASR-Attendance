#!/usr/bin/env bash
#
# Start Voice Attendance (or run its tests / benchmarks).
#
#   ./run.sh              start the app
#   ./run.sh --dev        start with hot-reloading frontend on :5173
#   ./run.sh --test       run the test suite
#   ./run.sh --benchmark  benchmark the ASR backends on this machine
#   ./run.sh --eval       evaluate the matching pipeline
#   ./run.sh --preload    download the speech model, then exit

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

BOLD=$'\033[1m'; DIM=$'\033[2m'; GREEN=$'\033[32m'; YELLOW=$'\033[33m'; RESET=$'\033[0m'

[[ -d .venv ]] || { echo "No .venv found. Run ./setup.sh first."; exit 1; }
# shellcheck disable=SC1091
source .venv/bin/activate
export PYTHONPATH="$ROOT/backend:${PYTHONPATH:-}"

PORT="${VA_PORT:-8420}"
MODE="serve"
case "${1:-}" in
  --dev)       MODE="dev" ;;
  --test)      MODE="test" ;;
  --benchmark) MODE="benchmark" ;;
  --eval)      MODE="eval" ;;
  --preload)   MODE="preload" ;;
  --help|-h)   sed -n '3,12p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
esac

case "$MODE" in
  test)
    cd backend && exec python -m pytest "${@:2}"
    ;;
  benchmark)
    exec python scripts/benchmark_asr.py --roster data/roster/sample_roster.csv "${@:2}"
    ;;
  eval)
    exec python scripts/eval_matching.py "${@:2}"
    ;;
  preload)
    exec python - <<'PY'
from app.asr.registry import EngineManager
from app.config import get_platform, get_settings

manager = EngineManager(get_settings(), get_platform())
print(f"Loading {manager.get().name} ({manager.get().model_id}) …")
print("Ready." if manager.ensure_loaded() else f"Failed: {manager.load_error}")
PY
    ;;
esac

# ------------------------------------------------------------- pre-flight --
python - <<'PY'
import sys
from pathlib import Path
from app.asr.registry import EngineManager, available_engines
from app.config import get_platform, get_settings

settings = get_settings()
platform_info = get_platform()
manager = EngineManager(settings, platform_info)

engines = available_engines()
engine = manager.get()
frontend_built = (Path(settings.frontend_dist) / "index.html").is_file()

BOLD, DIM, GREEN, YELLOW, RESET = "\033[1m", "\033[2m", "\033[32m", "\033[33m", "\033[0m"
tick, cross = f"{GREEN}Ready{RESET}", f"{YELLOW}Unavailable{RESET}"

print()
print(f"{BOLD}=================================================={RESET}")
print(f"{BOLD}  VOICE ATTENDANCE{RESET}")
print(f"{BOLD}=================================================={RESET}")
print()
print(f"  Machine     : {platform_info.chip}")
print(f"  ASR engine  : {engine.name} ({engine.model_id})")
print(f"  Compute     : {manager.acceleration_label(engine.name)}")
print(f"  Speech      : {tick if any(v for k, v in engines.items() if k != 'mock') else cross}")
print(f"  Frontend    : {tick if frontend_built else cross}")
print(f"  Database    : {settings.db_path}")
print(f"  Raw audio   : {'stored (opt-in is ON)' if settings.store_raw_audio else 'not stored'}")
if not frontend_built:
    print()
    print(f"  {YELLOW}The frontend is not built. Run ./setup.sh{RESET}")
PY

echo ""
echo "  ${BOLD}Open:${RESET} http://localhost:${PORT}"
echo "  ${DIM}The speech model loads in the background; the app is usable straight away.${RESET}"
echo "  ${DIM}Press Ctrl+C to stop.${RESET}"
echo ""

if [[ "$MODE" == "dev" ]]; then
  export VA_DEV_MODE=true
  ( cd frontend && npm run dev ) &
  VITE_PID=$!
  trap 'kill $VITE_PID 2>/dev/null || true' EXIT
  echo "  ${BOLD}Dev frontend:${RESET} http://localhost:5173"
  exec python -m uvicorn app.main:app --host 127.0.0.1 --port "$PORT" --reload --app-dir backend
fi

exec python -m uvicorn app.main:app --host 127.0.0.1 --port "$PORT" --app-dir backend
