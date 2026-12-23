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
$dataDir = if ([string]::IsNullOrWhiteSpace($env:CINE_DATA_DIR)) { Join-Path $root "data" } else { $env:CINE_DATA_DIR }
if (-not [System.IO.Path]::IsPathRooted($dataDir)) { $dataDir = Join-Path $root $dataDir }
$env:CINE_DATA_DIR = [System.IO.Path]::GetFullPath($dataDir)
function Invoke-Checked([string]$Name, [scriptblock]$Command) { & $Command; if ($LASTEXITCODE -ne 0) { throw "$Name failed with exit code $LASTEXITCODE" } }
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) { throw "uv is required. Install it from https://docs.astral.sh/uv/" }
Invoke-Checked "uv sync" { uv --directory backend sync --python 3.12 }
if ($Rebuild -or -not (Test-Path "backend/static/index.html")) {
  if (-not (Get-Command pnpm -ErrorAction SilentlyContinue)) { throw "pnpm is required to build the frontend." }
  Push-Location frontend
  try { Invoke-Checked "pnpm install" { pnpm install --frozen-lockfile }; Invoke-Checked "pnpm build" { pnpm run build } } finally { Pop-Location }
}
if (-not $env:CINE_HOST) { $env:CINE_HOST = "127.0.0.1" }
if (-not $env:CINE_PORT) { $env:CINE_PORT = "8765" }
$uvArgs = @("--directory", "backend", "run", "--python", "3.12", "uvicorn", "app.main:create_app", "--factory", "--host", $env:CINE_HOST, "--port", $env:CINE_PORT)
$server = Start-Process -FilePath (Get-Command uv).Source -ArgumentList $uvArgs -PassThru -NoNewWindow
try {
  $ready = $false; $deadline = (Get-Date).AddSeconds(30)
  while ((Get-Date) -lt $deadline) {
    if ($server.HasExited) { throw "Uvicorn exited before becoming ready (exit code $($server.ExitCode))." }
    try { $response = Invoke-WebRequest -UseBasicParsing "http://127.0.0.1:$($env:CINE_PORT)/api/v1/health"; if ($response.StatusCode -eq 200) { $ready = $true; break } } catch {}
    Start-Sleep -Milliseconds 250
  }
  if (-not $ready) { throw "Uvicorn did not become healthy within 30 seconds." }
  if (-not $NoBrowser) { Start-Process "http://127.0.0.1:$($env:CINE_PORT)" }
  $server.WaitForExit()
  exit $server.ExitCode
} finally { if (-not $server.HasExited) { Stop-Process -Id $server.Id -Force -ErrorAction SilentlyContinue } }
