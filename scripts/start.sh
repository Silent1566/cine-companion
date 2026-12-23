#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
if [[ -f .env ]]; then set -a; source .env; set +a; fi
REBUILD=0
NO_BROWSER=0
for arg in "$@"; do
  case "$arg" in --rebuild) REBUILD=1 ;; --no-browser) NO_BROWSER=1 ;; *) echo "Unknown option: $arg" >&2; exit 2 ;; esac
done
command -v uv >/dev/null || { echo "uv is required." >&2; exit 1; }
uv --directory backend sync --python 3.12
if [[ "$REBUILD" == 1 || ! -f backend/static/index.html ]]; then
  command -v pnpm >/dev/null || { echo "pnpm is required to build the frontend." >&2; exit 1; }
  (cd frontend && pnpm install --frozen-lockfile && pnpm run build)
fi
host="${CINE_HOST:-127.0.0.1}"
port="${CINE_PORT:-8765}"
if [[ "$NO_BROWSER" == 0 ]]; then
  url="http://127.0.0.1:${port}"
  if command -v open >/dev/null; then open "$url" >/dev/null 2>&1 &
  elif command -v xdg-open >/dev/null; then xdg-open "$url" >/dev/null 2>&1 &
  fi
fi
exec uv --directory backend run --python 3.12 uvicorn app.main:create_app --factory --host "$host" --port "$port"
