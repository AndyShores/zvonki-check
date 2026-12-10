# Остановка бота «Проверка звонка».
$ErrorActionPreference = "Stop"
$Project = $PSScriptRoot
$PidFile = Join-Path $Project "zvonki.pid"

if (-not (Test-Path $PidFile)) {
    "PID file not found, nothing to stop"
    exit 0
}
$pid2 = Get-Content $PidFile
$proc = Get-Process -Id ([int]$pid2) -ErrorAction SilentlyContinue
if ($proc) {
    Stop-Process -Id ([int]$pid2) -Force
    "Stopped PID $pid2"
} else {
    "Process $pid2 not running"
}
Remove-Item $PidFile -ErrorAction SilentlyContinue
