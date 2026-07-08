$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$SharedVenvPython = Join-Path (Split-Path -Parent $ScriptDir) ".venv\Scripts\python.exe"
$PythonExe = if ($env:REPLICA_PYTHON) {
    $env:REPLICA_PYTHON
} elseif (Test-Path $SharedVenvPython) {
    $SharedVenvPython
} else {
    "python"
}

if ($args.Count -lt 1) {
    Write-Host "用法: .\run_auto_replicate.ps1 <视频文件> [额外参数...]"
    exit 1
}

if (-not $env:REPLICA_FFMPEG_DIR -and (Test-Path "C:\ffmpeg\bin")) {
    $env:REPLICA_FFMPEG_DIR = "C:\ffmpeg\bin"
}

if (-not $env:REPLICA_ENV_FILE) {
    $env:REPLICA_ENV_FILE = Join-Path $ScriptDir ".env"
}

& $PythonExe (Join-Path $ScriptDir "auto_replicate.py") @args
exit $LASTEXITCODE
