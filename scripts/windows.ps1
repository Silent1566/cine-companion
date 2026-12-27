#requires -Version 7.0
param(
    [Parameter(Mandatory, Position=0)][ValidateSet("start", "backup", "restore")][string]$Action,
    [string]$Database,
    [string]$TargetDatabase,
    [string]$Archive,
    [string]$DataDirectory,
    [ValidateRange(1, 65535)][int]$Port = 8765,
    [string]$Python = (Join-Path $PSScriptRoot "../backend/.venv/Scripts/python.exe")
)
Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$backend = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "../backend")).Path
$process = [System.Diagnostics.ProcessStartInfo]::new()
$process.FileName = (Resolve-Path -LiteralPath $Python).Path
$process.WorkingDirectory = $backend
$process.UseShellExecute = $false

function Get-RequiredPath([string]$Path, [string]$Name) {
    if ([string]::IsNullOrWhiteSpace($Path)) { throw "Specify -$Name explicitly." }
    return $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Path)
}

switch ($Action) {
    "start" {
        $process.Environment["CINE_DATA_DIR"] = Get-RequiredPath $DataDirectory "DataDirectory"
        $process.Environment["CINE_STATIC_DIR"] = Join-Path $backend "static"
        $process.Environment["CINE_HOST"] = "127.0.0.1"
        $process.Environment["CINE_PORT"] = [string]$Port
        $command = @("uvicorn", "app.main:create_app", "--factory", "--host", "127.0.0.1", "--port", "$Port")
    }
    "backup" {
        $command = @("app.db.backup", "backup", "--database", (Get-RequiredPath $Database "Database"),
                     "--archive", (Get-RequiredPath $Archive "Archive"))
    }
    "restore" {
        $command = @("app.db.backup", "restore", "--target-database", (Get-RequiredPath $TargetDatabase "TargetDatabase"),
                     "--archive", (Get-RequiredPath $Archive "Archive"))
    }
}
foreach ($argument in (@("-B", "-E", "-s", "-m") + $command)) { $process.ArgumentList.Add($argument) }
$child = [System.Diagnostics.Process]::Start($process)
$child.WaitForExit()
exit $child.ExitCode
