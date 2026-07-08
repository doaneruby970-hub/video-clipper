param(
    [Parameter(Mandatory=$true)]
    [string]$InputDir,

    [string]$OutDir = "",

    [string]$ExampleVideo = "",

    [switch]$Recursive,

    [switch]$Render,

    [switch]$Fast,

    [switch]$NoLLM,

    [switch]$ReuseAnalysis,

    [int]$Limit = 0,

    [int]$MaxVariants = 3,

    [int]$MinViralScore = 62
)

$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$Python = "python"
if (!(Test-Path -LiteralPath $Python)) {
    $Python = "python"
}

$ArgsList = @(
    (Join-Path $ScriptDir "viral_batch.py"),
    "--input-dir", $InputDir,
    "--max-variants", "$MaxVariants",
    "--min-viral-score", "$MinViralScore"
)

if ($OutDir) {
    $ArgsList += @("--outdir", $OutDir)
}
if ($ExampleVideo) {
    $ArgsList += @("--example-video", $ExampleVideo)
}
if ($Recursive) {
    $ArgsList += "--recursive"
}
if ($Render) {
    $ArgsList += "--render"
}
if ($Fast) {
    $ArgsList += "--fast"
}
if ($NoLLM) {
    $ArgsList += "--no-llm"
}
if ($ReuseAnalysis) {
    $ArgsList += "--reuse-analysis"
}
if ($Limit -gt 0) {
    $ArgsList += @("--limit", "$Limit")
}

& $Python @ArgsList
