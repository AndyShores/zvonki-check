# Запуск бота «Проверка звонка» фоном (паттерн domain-watch): pythonw + pid-файл + логи.
$ErrorActionPreference = "Stop"
$Project = $PSScriptRoot
$Python = Join-Path $Project "..\opencode-telegram-bot\.venv\Scripts\pythonw.exe"
$Python = (Resolve-Path $Python).Path
$Script = Join-Path $Project "bot.py"
$PidFile = Join-Path $Project "zvonki.pid"
$LogDir = Join-Path $Project "logs"
if (-not (Test-Path $LogDir)) { New-Item -ItemType Directory $LogDir | Out-Null }

if (Test-Path $PidFile) {
    $old = Get-Content $PidFile -ErrorAction SilentlyContinue
    if ($old) {
        $proc = Get-Process -Id ([int]$old) -ErrorAction SilentlyContinue
        if ($proc) {
            "Already running, PID $old"
            exit 0
        }
    }
    Remove-Item $PidFile -ErrorAction SilentlyContinue
}

# pythonw пишет логи сам в logs\bot.log (sys.stderr у pythonw отсутствует),
# поэтому редирект потоков не нужен — как в domain-watch.
Start-Process -FilePath $Python -ArgumentList @("bot.py") -WorkingDirectory $Project -WindowStyle Hidden | Out-Null
Start-Sleep -Seconds 3
if (Test-Path $PidFile) {
    "Started, PID $(Get-Content $PidFile)"
} else {
    "Started, PID file not created yet - check logs\bot.log"
}
