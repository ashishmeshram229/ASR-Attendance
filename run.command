#!/usr/bin/env bash
# Double-clickable launcher for Finder.
# Opens the browser once the server is answering, then follows the log.
cd "$(dirname "${BASH_SOURCE[0]}")"

PORT="${VA_PORT:-8420}"

if [[ ! -d .venv ]]; then
  echo "First run — setting up. This takes a few minutes."
  ./setup.sh || { echo; echo "Setup failed. Press any key to close."; read -r -n1; exit 1; }
fi

./run.sh &
SERVER_PID=$!
trap 'kill $SERVER_PID 2>/dev/null || true' EXIT

for _ in $(seq 1 60); do
  if curl -s -o /dev/null "http://localhost:${PORT}/api/health"; then
    open "http://localhost:${PORT}"
    break
  fi
  sleep 1
done

wait $SERVER_PID
