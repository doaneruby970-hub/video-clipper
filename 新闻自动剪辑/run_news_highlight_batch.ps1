$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$PythonExe = if ($env:NEWS_HIGHLIGHT_PYTHON) { $env:NEWS_HIGHLIGHT_PYTHON } else { "python" }
$Runner = Join-Path $ScriptDir "run_news_highlight.ps1"

$InputDir = if ($args.Count -ge 1) { $args[0] } else { ".\downloads" }
$OutputRoot = if ($args.Count -ge 2) { $args[1] } else { Join-Path $ScriptDir "runs\batch" }

if (-not $env:NEWS_HIGHLIGHT_WHISPER_MODEL) {
    $env:NEWS_HIGHLIGHT_WHISPER_MODEL = "tiny"
}

if (-not (Test-Path $InputDir)) {
    throw "输入目录不存在: $InputDir"
}

New-Item -ItemType Directory -Force -Path $OutputRoot | Out-Null
$SummaryPath = Join-Path $OutputRoot "batch_summary.jsonl"
if (-not (Test-Path $SummaryPath)) {
    New-Item -ItemType File -Path $SummaryPath | Out-Null
}

function Get-Slug {
    param([string]$Name)
    $base = [System.IO.Path]::GetFileNameWithoutExtension($Name).ToLowerInvariant()
    $base = [regex]::Replace($base, "[^a-z0-9]+", "_").Trim("_")
    if ([string]::IsNullOrWhiteSpace($base)) {
        $base = "video"
    }
    if ($base.Length -gt 80) {
        $base = $base.Substring(0, 80)
    }
    return $base
}

Get-ChildItem -Path $InputDir -File -Filter *.mp4 | Sort-Object Name | ForEach-Object {
    $video = $_.FullName
    $hashBytes = [System.Security.Cryptography.SHA1]::Create().ComputeHash([System.Text.Encoding]::UTF8.GetBytes($video))
    $hash = -join ($hashBytes | ForEach-Object { $_.ToString("x2") })
    $hash = $hash.Substring(0, 10)
    $outdir = Join-Path $OutputRoot ("{0}_{1}" -f (Get-Slug $_.Name), $hash)
    $report = Join-Path $outdir "report.json"

    if (Test-Path $report) {
        try {
            $reportJson = Get-Content -Raw -Path $report | ConvertFrom-Json
            if ($reportJson.status -eq "ok" -or $reportJson.status -like "skipped_*") {
                Write-Host "SKIP existing $($reportJson.status): $($_.Name)"
                Add-Content -Path $SummaryPath -Value ((Get-Content -Raw -Path $report).Trim())
                return
            }
        } catch {
        }
    }

    New-Item -ItemType Directory -Force -Path $outdir | Out-Null
    $runLog = Join-Path $outdir "run.log"
    Write-Host "RUN: $($_.Name)"

    $invokeArgs = @(
        "-ExecutionPolicy", "Bypass",
        "-File", $Runner,
        $video,
        "--outdir", $outdir,
        "--duration", "65",
        "--min-source-duration", "120",
        "--min-output-duration", "60",
        "--clip-length", "13",
        "--scan-interval", "5",
        "--min-score", "4",
        "--min-clip-duration", "8",
        "--max-clips", "6",
        "--no-burn-subtitles"
    )

    $process = Start-Process -FilePath "powershell.exe" -ArgumentList $invokeArgs -NoNewWindow -Wait -PassThru -RedirectStandardOutput $runLog -RedirectStandardError $runLog
    if ($process.ExitCode -eq 0 -and (Test-Path $report)) {
        Add-Content -Path $SummaryPath -Value ((Get-Content -Raw -Path $report).Trim())
    } else {
        $failed = @{
            video = $video
            status = "failed"
            outdir = $outdir
        } | ConvertTo-Json -Compress
        Add-Content -Path $SummaryPath -Value $failed
    }
}

Write-Host "Summary: $SummaryPath"
