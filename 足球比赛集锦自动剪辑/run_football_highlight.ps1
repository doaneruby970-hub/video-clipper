$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$SharedVenvPython = Join-Path (Split-Path -Parent $ScriptDir) ".venv\Scripts\python.exe"
$PythonExe = if ($env:FOOTBALL_HIGHLIGHT_PYTHON) {
    $env:FOOTBALL_HIGHLIGHT_PYTHON
} elseif (Test-Path $SharedVenvPython) {
    $SharedVenvPython
} else {
    "python"
}

if ($args.Count -lt 1) {
    Write-Host "用法: .\run_football_highlight.ps1 <视频文件> [额外参数...]"
    exit 1
}

# FFMPEG_DIR must be set via FOOTBALL_HIGHLIGHT_FFMPEG_DIR env var
# No hardcoded fallback path is provided.

if (-not $env:FOOTBALL_HIGHLIGHT_ENV_FILE) {
    $env:FOOTBALL_HIGHLIGHT_ENV_FILE = Join-Path $ScriptDir ".env"
}

& $PythonExe (Join-Path $ScriptDir "football_highlight_maker_v2_1.py") @args
exit $LASTEXITCODE
