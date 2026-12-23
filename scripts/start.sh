#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
if [[ -f .env ]]; then set -a; source .env; set +a; fi
if [[ -z "${CINE_DATA_DIR:-}" ]]; then CINE_DATA_DIR="$ROOT/data"; elif [[ "$CINE_DATA_DIR" != /* ]]; then CINE_DATA_DIR="$ROOT/$CINE_DATA_DIR"; fi
export CINE_DATA_DIR="$(cd "$(dirname "$CINE_DATA_DIR")" && pwd)/$(basename "$CINE_DATA_DIR")"
REBUILD=0
NO_BROWSER=0
for arg in "$@"; do case "$arg" in --rebuild) REBUILD=1 ;; --no-browser) NO_BROWSER=1 ;; *) echo "Unknown option: $arg" >&2; exit 2 ;; esac; done
command -v uv >/dev/null || { echo "uv is required." >&2; exit 1; }
uv --directory backend sync --python 3.12
if [[ "$REBUILD" == 1 || ! -f backend/static/index.html ]]; then command -v pnpm >/dev/null || { echo "pnpm is required to build the frontend." >&2; exit 1; }; (cd frontend && pnpm install --frozen-lockfile && pnpm run build); fi
host="${CINE_HOST:-127.0.0.1}"
port="${CINE_PORT:-8765}"
uv --directory backend run --python 3.12 uvicorn app.main:create_app --factory --host "$host" --port "$port" &
server_pid=$!
cleanup() { kill -TERM "$server_pid" 2>/dev/null || true; wait "$server_pid" 2>/dev/null || true; }
trap cleanup EXIT INT TERM
ready=0
for ((i=0; i<120; i++)); do
  if ! kill -0 "$server_pid" 2>/dev/null; then wait "$server_pid"; code=$?; echo "Uvicorn exited before becoming ready (exit code $code)." >&2; exit "$code"; fi
  if curl --silent --fail "http://127.0.0.1:${port}/api/v1/health" >/dev/null; then ready=1; break; fi
  sleep 0.25
done
if [[ "$ready" != 1 ]]; then echo "Uvicorn did not become healthy within 30 seconds." >&2; exit 1; fi
if [[ "$NO_BROWSER" == 0 ]]; then url="http://127.0.0.1:${port}"; if command -v open >/dev/null; then open "$url" >/dev/null 2>&1 & elif command -v xdg-open >/dev/null; then xdg-open "$url" >/dev/null 2>&1 & fi; fi
wait "$server_pid"
