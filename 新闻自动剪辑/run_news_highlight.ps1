$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$SharedVenvPython = Join-Path (Split-Path -Parent $ScriptDir) ".venv\Scripts\python.exe"
$PythonExe = if ($env:NEWS_HIGHLIGHT_PYTHON) {
    $env:NEWS_HIGHLIGHT_PYTHON
} elseif (Test-Path $SharedVenvPython) {
    $SharedVenvPython
} else {
    "python"
}

if ($args.Count -lt 1) {
    Write-Host "用法: .\run_news_highlight.ps1 <视频文件> [额外参数...]"
    exit 1
}

if (-not $env:NEWS_HIGHLIGHT_WHISPER_MODEL) {
    $env:NEWS_HIGHLIGHT_WHISPER_MODEL = "tiny"
}

# FFMPEG_DIR must be set via NEWS_HIGHLIGHT_FFMPEG_DIR env var
# No hardcoded fallback path is provided.

if (-not $env:NEWS_HIGHLIGHT_ENV_FILE) {
    $env:NEWS_HIGHLIGHT_ENV_FILE = Join-Path $ScriptDir ".env"
}

& $PythonExe (Join-Path $ScriptDir "news_highlight_maker_v1.py") @args
exit $LASTEXITCODE
