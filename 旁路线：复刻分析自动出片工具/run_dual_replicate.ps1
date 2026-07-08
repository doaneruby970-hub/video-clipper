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

if (-not $env:REPLICA_FFMPEG_DIR -and (Test-Path "C:\ffmpeg\bin")) {
    $env:REPLICA_FFMPEG_DIR = "C:\ffmpeg\bin"
}

if (-not $env:REPLICA_ENV_FILE) {
    $env:REPLICA_ENV_FILE = Join-Path $ScriptDir ".env"
}

& $PythonExe (Join-Path $ScriptDir "dual_replicate.py") @args
exit $LASTEXITCODE
