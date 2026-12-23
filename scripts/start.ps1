param([switch]$Rebuild, [switch]$NoBrowser)
Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
if (Test-Path ".env") {
  Get-Content ".env" | ForEach-Object {
    if ($_ -match "^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$") {
      $value = $matches[2].Trim().Trim([char]39).Trim([char]34)
      [Environment]::SetEnvironmentVariable($matches[1], $value, "Process")
    }
  }
}
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) { throw "uv is required. Install it from https://docs.astral.sh/uv/" }
uv --directory backend sync --python 3.12
if ($Rebuild -or -not (Test-Path "backend/static/index.html")) {
  if (-not (Get-Command pnpm -ErrorAction SilentlyContinue)) { throw "pnpm is required to build the frontend." }
  Push-Location frontend
  try { pnpm install --frozen-lockfile; pnpm run build } finally { Pop-Location }
}
if (-not $env:CINE_HOST) { $env:CINE_HOST = "127.0.0.1" }
if (-not $env:CINE_PORT) { $env:CINE_PORT = "8765" }
if (-not $NoBrowser) { Start-Process "http://127.0.0.1:$($env:CINE_PORT)" }
uv --directory backend run --python 3.12 uvicorn app.main:create_app --factory --host $env:CINE_HOST --port $env:CINE_PORT
