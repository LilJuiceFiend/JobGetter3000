[CmdletBinding()]
param([switch]$Benchmark,[switch]$NoPause)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$root = Join-Path $env:LOCALAPPDATA 'JobEngine-pass65'
$data = Join-Path $root 'data'
$exe = Join-Path $root '.venv\Scripts\python.exe'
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
        throw 'Configured Ollama model is unavailable. No cloud fallback will be used.'
    }
    Set-Location -LiteralPath $root
    $env:APPLYPILOT_DIR = $data
    $env:JOBGETTER_ROUTING = '1'
    $env:JOBGETTER_LOCAL_URL = 'http://127.0.0.1:11434/v1'
    $env:JOBGETTER_LOCAL_MODEL = $settings.model
    $env:PLAYWRIGHT_BROWSERS_PATH = Join-Path $root 'browsers'
    $bootstrap = @'
import os, runpy, sys
for key in ("JOBGETTER_CLOUD_SUMMARY","GEMINI_API_KEY","LLM_API_KEY","OPENAI_API_KEY",
            "LLM_URL","USAJOBS_API_KEY","USAJOBS_EMAIL","ADZUNA_APP_ID","ADZUNA_APP_KEY"):
    os.environ[key] = ""
module = sys.argv[1]
sys.argv = sys.argv[1:]
runpy.run_module(module, run_name="__main__")
'@
    if ($Benchmark) {
        $baseline = Join-Path $root 'backup\sqlite\applypilot.db'
        & $exe -I -c $bootstrap applypilot.jobgetter_benchmark --db $baseline --limit 20
    } else {
        & $exe -I -c $bootstrap applypilot.jobgetter_gui
    }
    $code = $LASTEXITCODE
} catch {
    Write-Host ('Pass 6.5 launcher: ' + $_.Exception.Message) -ForegroundColor Red
} finally {
    if ($null -ne $lock) { $lock.Dispose() }
    if (-not $NoPause) { [void](Read-Host 'Press Enter to close') }
}
exit $code
