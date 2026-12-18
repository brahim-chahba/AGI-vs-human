#!/usr/bin/env bash
# Browser journeys against a real server: simulation mode, throwaway database, no provider, no key.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PORT="${E2E_PORT:-8123}"
TMP="$(mktemp -d)"
LOG="$TMP/server.log"
cleanup() { [[ -n "${PID:-}" ]] && kill "$PID" 2>/dev/null || true; wait "${PID:-}" 2>/dev/null || true; rm -rf "$TMP"; }
trap cleanup EXIT

cd "$ROOT/frontend"
[[ -f dist/index.html && "${E2E_SKIP_BUILD:-0}" == "1" ]] || npm run build --silent

PASS="e2e-host-password"
HASH="$(cd "$ROOT/backend" && printf '%s\n' "$PASS" | uv run --quiet python -m app.cli hash-password)"

cd "$ROOT/backend"
env -i PATH="$PATH" HOME="$HOME" \
  APP_ENV=test PUBLIC_BASE_URL="http://127.0.0.1:$PORT" \
  DATABASE_URL="sqlite+aiosqlite:///$TMP/e2e.db" DATA_DIR="$TMP" REPLAY_DIR="$TMP/replays" \
  SESSION_SECRET="e2e-$(date +%s)-$RANDOM-$RANDOM-$RANDOM" HOST_PASSWORD_HASH="$HASH" \
  AI_MODE=simulation SIMULATION_SPEED=0.15 STATIC_DIR="$ROOT/frontend/dist" \
  uv run --quiet uvicorn app.main:app --host 127.0.0.1 --port "$PORT" --workers 1 >"$LOG" 2>&1 &
PID=$!
for _ in $(seq 1 90); do
  curl -sf "http://127.0.0.1:$PORT/api/health" >/dev/null && break
  kill -0 "$PID" 2>/dev/null || { cat "$LOG"; exit 1; }
  sleep 1
done

cd "$ROOT/frontend"
E2E_BASE_URL="http://127.0.0.1:$PORT" E2E_HOST_PASSWORD="$PASS" npx playwright test "$@" || { echo "--- server log ---"; tail -50 "$LOG"; exit 1; }
