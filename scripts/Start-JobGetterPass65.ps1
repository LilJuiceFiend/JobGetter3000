[CmdletBinding()]
param([switch]$Benchmark,[switch]$LocalOnly,[switch]$ConfigureCloud,[switch]$CloudProbe,[switch]$NoPause)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$root = 'C:\JobGetter3000\deployment'
$data = Join-Path $root 'data'
$exe = Join-Path $root 'runtime\Scripts\python.exe'
$receipt = Join-Path $root 'deployment.json'
$lock = $null
$code = 1
try {
    if (-not (Test-Path -LiteralPath $receipt -PathType Leaf) -or
        -not (Test-Path -LiteralPath $exe -PathType Leaf) -or
        -not (Test-Path -LiteralPath (Join-Path $data 'applypilot.db') -PathType Leaf)) {
        throw 'Complete the Pass 6.5 installer first.'
    }
    $settings = Get-Content -LiteralPath $receipt -Raw | ConvertFrom-Json
    $lock = [IO.File]::Open((Join-Path $root 'launcher.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
    $models = Invoke-RestMethod -Uri 'http://127.0.0.1:11434/api/tags' -TimeoutSec 10
    if (-not @($models.models | Where-Object { $_.name -ceq $settings.model }).Count) {
        throw 'Configured Ollama model is unavailable. Start Ollama before launching.'
    }
    Set-Location -LiteralPath $root
    $env:APPLYPILOT_DIR = $data
    $env:JOBGETTER_ROUTING = '1'
    $env:JOBGETTER_LOCAL_URL = 'http://127.0.0.1:11434/v1'
    $env:JOBGETTER_LOCAL_MODEL = $settings.model
    $env:PLAYWRIGHT_BROWSERS_PATH = Join-Path $root 'browsers'
    $bootstrap = Join-Path $PSScriptRoot 'launch_jobgetter_pass65.py'
    if ($ConfigureCloud) {
        & $exe -I $bootstrap configure (Join-Path $root 'backups')
    } elseif ($CloudProbe) {
        & $exe -I $bootstrap probe
    } elseif ($Benchmark) {
        $baseline = Join-Path $root 'backups\sqlite\applypilot.db'
        & $exe -I $bootstrap local applypilot.jobgetter_benchmark --db $baseline --limit 20
    } elseif ($LocalOnly) {
        & $exe -I $bootstrap local applypilot.jobgetter_gui
    } else {
        & $exe -I $bootstrap cloud applypilot.jobgetter_gui
    }
    $code = $LASTEXITCODE
} catch {
    Write-Host ('Pass 6.5 launcher: ' + $_.Exception.Message) -ForegroundColor Red
} finally {
    if ($null -ne $lock) { $lock.Dispose() }
    if (-not $NoPause) { [void](Read-Host 'Press Enter to close') }
}
exit $code
