param(
    [Parameter(Mandatory=$true)]
    [string]$MaterialVideo,

    [string]$ExampleVideo = "",

    [string]$OutDir = "",

    [string]$Title = "",

    [switch]$Render,

    [switch]$BuildFrameCache,

    [switch]$Fast,

    [switch]$NoLLM,

    [switch]$NoRevise,

    [switch]$ReuseAnalysis,

    [switch]$GroupVision,

    [int]$GroupSize = 10,

    [int]$LimitExampleGroups = 0,

    [int]$LimitMaterialGroups = 0,

    [int]$StartExampleGroup = 0,

    [int]$EndExampleGroup = 0,

    [int]$StartMaterialGroup = 0,

    [int]$EndMaterialGroup = 0,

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
    (Join-Path $ScriptDir "viral_factory.py"),
    "--material-video", $MaterialVideo,
    "--max-variants", "$MaxVariants",
    "--min-viral-score", "$MinViralScore"
)

if ($ExampleVideo) {
    $ArgsList += @("--example-video", $ExampleVideo)
}
if ($OutDir) {
    $ArgsList += @("--outdir", $OutDir)
}
if ($Title) {
    $ArgsList += @("--title", $Title)
}
if ($Render) {
    $ArgsList += "--render"
}
if ($BuildFrameCache) {
    $ArgsList += "--build-frame-cache"
}
if ($Fast) {
    $ArgsList += "--fast"
}
if ($NoLLM) {
    $ArgsList += "--no-llm"
}
if ($NoRevise) {
    $ArgsList += "--no-revise"
}
if ($ReuseAnalysis) {
    $ArgsList += "--reuse-analysis"
}
if ($GroupVision) {
    $ArgsList += "--group-vision"
}
if ($GroupSize -gt 0) {
    $ArgsList += @("--group-size", "$GroupSize")
}
if ($LimitExampleGroups -gt 0) {
    $ArgsList += @("--limit-example-groups", "$LimitExampleGroups")
}
if ($LimitMaterialGroups -gt 0) {
    $ArgsList += @("--limit-material-groups", "$LimitMaterialGroups")
}
if ($StartExampleGroup -gt 0) {
    $ArgsList += @("--start-example-group", "$StartExampleGroup")
}
if ($EndExampleGroup -gt 0) {
    $ArgsList += @("--end-example-group", "$EndExampleGroup")
}
if ($StartMaterialGroup -gt 0) {
    $ArgsList += @("--start-material-group", "$StartMaterialGroup")
}
if ($EndMaterialGroup -gt 0) {
    $ArgsList += @("--end-material-group", "$EndMaterialGroup")
}

& $Python @ArgsList
