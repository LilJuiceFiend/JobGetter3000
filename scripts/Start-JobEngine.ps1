[CmdletBinding()]
param([switch]$LocalOnly,[switch]$Benchmark,[switch]$ConfigureCloud,[switch]$CloudProbe,[switch]$Readiness,[switch]$NoPause)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$root = Join-Path $PSScriptRoot 'deployment'
$data = Join-Path $root 'data'
$receipt = Join-Path $root 'deployment.json'
$lock = $null
$code = 1
function Assert-OllamaModel([string]$ModelName, [string]$TagsUri = 'http://127.0.0.1:11434/api/tags') {
    # The loopback health check must not use the Windows system proxy.
    $response = $null
    $reader = $null
    try {
        $request = [Net.HttpWebRequest]::Create($TagsUri)
        $request.Proxy = $null
        $request.AllowAutoRedirect = $false
        $request.Timeout = 10000
        $request.ReadWriteTimeout = 10000
        $response = $request.GetResponse()
        if ([int]$response.StatusCode -ne 200) { throw 'Unexpected HTTP status.' }
        $reader = New-Object IO.StreamReader($response.GetResponseStream())
        $models = $reader.ReadToEnd() | ConvertFrom-Json
        if ($null -eq $models -or $models.PSObject.Properties.Name -notcontains 'models') {
            throw 'Invalid Ollama tags response.'
        }
    } catch {
        throw ('Ollama local API check failed: ' + $_.Exception.Message +
            '. Start Ollama and check ollama list; then retry. No model was downloaded.')
    } finally {
        if ($null -ne $reader) { $reader.Dispose() }
        if ($null -ne $response) { $response.Dispose() }
    }
    if (-not @($models.models | Where-Object { $_.name -ceq $ModelName }).Count) {
        throw "Ollama model unavailable: $ModelName. Check ollama list."
    }
}
try {
    if (-not (Test-Path -LiteralPath $receipt -PathType Leaf) -or
        -not (Test-Path -LiteralPath (Join-Path $data 'applypilot.db') -PathType Leaf)) {
        throw 'Run Install-JobEngine.ps1 first.'
    }
    $lock = [IO.File]::Open((Join-Path $root 'launcher.lock'),'OpenOrCreate','ReadWrite','None')
    $settings = Get-Content -LiteralPath $receipt -Raw | ConvertFrom-Json
    if ($settings.PSObject.Properties.Name -notcontains 'release' -or
        $settings.release -notmatch '^releases\\[a-f0-9]{12}-[0-9]{8}-[0-9]{6}-[a-f0-9]{8}$') {
        throw 'Run the latest Install-JobEngine.ps1 to prepare the permanent launcher.'
    }
    $release = Join-Path $root $settings.release
    $exe = Join-Path $release 'venv\Scripts\python.exe'
    $bootstrap = Join-Path $release 'launch.py'
    if (-not (Test-Path -LiteralPath $exe -PathType Leaf) -or -not (Test-Path -LiteralPath $bootstrap -PathType Leaf)) {
        throw 'Installed runtime incomplete. Do not delete data; inspect the installation.'
    }
    try { Assert-OllamaModel $settings.model } catch { Write-Warning "Local Ollama model unavailable; review and configured cloud work remain available. Local inference will be held until Ollama is ready." }
    Set-Location -LiteralPath $root
    $env:APPLYPILOT_DIR = $data
    $env:JOBGETTER_ROUTING = '1'
    $env:JOBGETTER_LOCAL_URL = 'http://127.0.0.1:11434/v1'
    $env:JOBGETTER_LOCAL_MODEL = $settings.model
    if ($settings.PSObject.Properties.Name -contains 'readiness' -and $settings.readiness -eq 1) {
        $env:PLAYWRIGHT_BROWSERS_PATH = Join-Path $release 'browsers'
        & $exe -I -m applypilot.readiness verify-browser --release $release
        if ($LASTEXITCODE -ne 0) { throw 'Installed Chromium readiness failed. Rerun Install-JobEngine.ps1 to stage a repair.' }
    } else {
        # Keep previously selected releases usable if an update fails before publication.
        $env:PLAYWRIGHT_BROWSERS_PATH = Join-Path $root 'browsers'
        Write-Warning 'This is the earlier runtime, without Pass 8.4 readiness certification. Update before relying on browser operations.'
        if ($Readiness) { throw 'Install Pass 8.4 before running readiness diagnostics.' }
    }
    $env:JOBGETTER_RUNTIME_LOCK = Join-Path $root 'runtime.lock'
    Write-Host ('JobGetter3000 | '+$settings.commit.Substring(0,12))
    $config = Join-Path $data 'cloud-config.json'
    $summary = Join-Path $data 'cloud-summary.txt'
    if ($Readiness) {
        & $exe -I -m applypilot.readiness browser-smoke --release $release
        if ($LASTEXITCODE -ne 0) { throw 'Offline browser smoke failed.' }
        & $exe -I $bootstrap readiness
        $code = $LASTEXITCODE
    } elseif ($ConfigureCloud) {
        & $exe -I $bootstrap configure (Join-Path $root 'backups')
        $code = $LASTEXITCODE
    } elseif ($CloudProbe) {
        & $exe -I $bootstrap probe
        $code = $LASTEXITCODE
    } elseif ($Benchmark) {
        & $exe -I $bootstrap local applypilot.jobgetter_benchmark --db (Join-Path $root 'backups\sqlite\applypilot.db') --limit 20
        $code = $LASTEXITCODE
    } elseif ($LocalOnly) {
        & $exe -I $bootstrap local applypilot.jobgetter_gui
        $code = $LASTEXITCODE
    } else {
        if (-not (Test-Path -LiteralPath $config) -and -not (Test-Path -LiteralPath $summary)) {
            Write-Host 'One-time cloud configuration. Review the exact anonymous summary before approval.'
            $oldSummary = Join-Path $root 'backups\raw\cloud-summary.txt'
            if (Test-Path -LiteralPath $oldSummary -PathType Leaf) {
                Write-Host "Existing summary available at: $oldSummary"
            }
            & $exe -I $bootstrap configure (Join-Path $root 'backups')
            if ($LASTEXITCODE -ne 0) { throw 'Cloud configuration incomplete.' }
            & $exe -I $bootstrap probe
            if ($LASTEXITCODE -ne 0) { throw 'Cloud response not confirmed. Retry with -CloudProbe after checking credentials and quotas.' }
        }
        & $exe -I $bootstrap cloud applypilot.jobgetter_gui
        $code = $LASTEXITCODE
    }
} catch {
    Write-Host ('JobGetter3000: '+$_.Exception.Message) -ForegroundColor Red
} finally {
    if ($null -ne $lock) { $lock.Dispose() }
    if (-not $NoPause) { [void](Read-Host 'Press Enter to close') }
}
exit $code
