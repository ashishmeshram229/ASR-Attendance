#!/usr/bin/env bash
#
# One-time setup for Voice Attendance on macOS (Apple Silicon).
#
# Design rule: nothing here is allowed to leave the app unusable. The ASR
# backends are installed in a separate, non-fatal step, because a failed wheel
# build should degrade the app to "typing works" rather than "setup failed".

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

BOLD=$'\033[1m'; DIM=$'\033[2m'; GREEN=$'\033[32m'; YELLOW=$'\033[33m'
RED=$'\033[31m'; RESET=$'\033[0m'

say()  { printf '%s\n' "$*"; }
ok()   { printf '  %s✓%s %s\n' "$GREEN" "$RESET" "$*"; }
warn() { printf '  %s!%s %s\n' "$YELLOW" "$RESET" "$*"; }
die()  { printf '  %s✗%s %s\n' "$RED" "$RESET" "$*"; exit 1; }

say ""
say "${BOLD}==================================================${RESET}"
say "${BOLD}  VOICE ATTENDANCE — SETUP${RESET}"
say "${BOLD}==================================================${RESET}"
say ""

# ---------------------------------------------------------------- platform --
OS="$(uname -s)"; ARCH="$(uname -m)"
say "${BOLD}Platform${RESET}"
if [[ "$OS" == "Darwin" && "$ARCH" == "arm64" ]]; then
  CHIP="$(sysctl -n machdep.cpu.brand_string 2>/dev/null || echo 'Apple Silicon')"
  ok "$CHIP"
  APPLE_SILICON=1
else
  warn "$OS/$ARCH — not Apple Silicon; the CPU backend will be used"
  APPLE_SILICON=0
fi

# ------------------------------------------------------------------ python --
say ""
say "${BOLD}Python${RESET}"
PYTHON=""
for candidate in python3.12 python3.11 python3; do
  if command -v "$candidate" >/dev/null 2>&1; then
    version="$("$candidate" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
    major="${version%%.*}"; minor="${version##*.}"
    if [[ "$major" -eq 3 && "$minor" -ge 10 ]]; then PYTHON="$candidate"; break; fi
  fi
done
[[ -n "$PYTHON" ]] || die "Python 3.10+ is required. Install it with: brew install python@3.12"
ok "$($PYTHON --version) at $(command -v "$PYTHON")"

# -------------------------------------------------------------------- node --
say ""
say "${BOLD}Node${RESET}"
command -v node >/dev/null 2>&1 || die "Node 18+ is required. Install it with: brew install node"
NODE_MAJOR="$(node -p 'process.versions.node.split(".")[0]')"
[[ "$NODE_MAJOR" -ge 18 ]] || die "Node 18+ is required (found $(node -v))"
ok "$(node -v), npm $(npm -v)"

# --------------------------------------------------------------- venv+deps --
say ""
say "${BOLD}Python environment${RESET}"
if [[ ! -d .venv ]]; then
  "$PYTHON" -m venv .venv
  ok "created .venv"
else
  ok "reusing .venv"
fi
# shellcheck disable=SC1091
source .venv/bin/activate
python -m pip install --quiet --upgrade pip setuptools wheel
python -m pip install --quiet -r backend/requirements.txt
ok "core dependencies installed"

# ------------------------------------------------------------------ ASR ----
say ""
say "${BOLD}Speech recognition${RESET}"
say "${DIM}  Installing separately: a failure here leaves the app fully usable${RESET}"
say "${DIM}  with manual entry, which is better than failing the whole setup.${RESET}"

ASR_OK=0
if [[ "$APPLE_SILICON" -eq 1 ]]; then
  if python -m pip install --quiet mlx-whisper 2>/dev/null; then
    ok "mlx-whisper (Apple GPU via Metal — fastest on this machine)"
    ASR_OK=1
  else
    warn "mlx-whisper could not be installed"
  fi
fi
if python -m pip install --quiet faster-whisper 2>/dev/null; then
  ok "faster-whisper (CPU fallback)"
  ASR_OK=1
else
  warn "faster-whisper could not be installed"
fi
if [[ "$ASR_OK" -eq 0 ]]; then
  warn "No speech backend installed — the app will run in manual-entry mode."
  warn "Retry later with:  source .venv/bin/activate && pip install -r backend/requirements-asr.txt"
fi

# -------------------------------------------------------------- frontend ---
say ""
say "${BOLD}Frontend${RESET}"
pushd frontend >/dev/null
npm install --silent --no-audit --no-fund
npm run build --silent
popd >/dev/null
ok "built to frontend/dist"

# -------------------------------------------------------------- database ---
say ""
say "${BOLD}Data${RESET}"
mkdir -p data/roster data/sessions data/calibration models
python - <<'PY'
import sys
from pathlib import Path
sys.path.insert(0, str(Path("backend").resolve()))
from app.config import get_settings
from app.database.db import init_database
settings = get_settings()
init_database(settings.db_path)
print(f"  \033[32m✓\033[0m database ready at {settings.db_path}")
PY

if [[ ! -f data/roster/sample_roster.csv ]]; then
  python scripts/make_sample_roster.py >/dev/null
  ok "sample roster written to data/roster/sample_roster.csv"
fi

# --------------------------------------------------------------- model ----
say ""
say "${BOLD}Speech model${RESET}"
if [[ "$ASR_OK" -eq 1 ]]; then
  say "  The model downloads on first use (~480 MB for the default 'small')."
  say "  To fetch it now instead of during your first class, run:"
  say "${DIM}    ./run.sh --preload${RESET}"
else
  say "  Skipped — no backend installed."
fi

say ""
say "${BOLD}==================================================${RESET}"
say "${BOLD}  SETUP COMPLETE${RESET}"
say "${BOLD}==================================================${RESET}"
say ""
say "  Start the app:      ${BOLD}./run.sh${RESET}"
say "  Or double-click:    ${BOLD}run.command${RESET}"
say "  Run the tests:      ${BOLD}./run.sh --test${RESET}"
say "  Benchmark the ASR:  ${BOLD}./run.sh --benchmark${RESET}"
say ""
