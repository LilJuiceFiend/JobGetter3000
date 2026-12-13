[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$DataDirectory,
    [Parameter(Mandatory=$true)][string]$Python,
    [switch]$Console,
    [switch]$NoReview,
    [switch]$NoReport,
    [switch]$NoPause
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$exitCode = 1
try {
    $data = [System.IO.Path]::GetFullPath($DataDirectory)
    $pythonExe = [System.IO.Path]::GetFullPath($Python)
    if (-not (Test-Path -LiteralPath $pythonExe -PathType Leaf)) {
        throw 'The isolated Python environment is missing. Run Install-JobGetterLauncher.ps1 first.'
    }
    if (-not (Test-Path -LiteralPath $data -PathType Container)) {
        throw 'The selected data directory does not exist. Set up isolated test data first.'
    }
    $env:APPLYPILOT_DIR = $data
    $env:JOBGETTER_ROUTING = '1'
    # No automatic cloud key import, no transcript of personal answers.
    # Existing local .env and explicit cloud-summary approval retain their meaning.
    if (-not $Console -and -not $NoReview -and -not $NoReport) {
        Write-Host 'JobGetter3000 | Local graphical workspace'
        & $pythonExe -m applypilot.jobgetter_gui
        $exitCode = $LASTEXITCODE
    } else {
    Write-Host 'JobGetter3000 | Daily search and preparation'
    & $pythonExe -m applypilot.jobgetter_daily run
    $exitCode = $LASTEXITCODE
    if ($exitCode -in @(0,2)) {
        $report = Join-Path $data 'jobgetter-private\operations\reports\latest.html'
        if (-not $NoReport -and (Test-Path -LiteralPath $report -PathType Leaf)) {
            Start-Process -FilePath $report
        }
        if (-not $NoReview) {
            & $pythonExe -m applypilot.jobgetter_daily review
            $reviewExit = $LASTEXITCODE
            if ($reviewExit -ne 0) { $exitCode = $reviewExit }
        }
    } else {
        Write-Warning 'Run did not complete. No stale report was opened. Inspect the console and saved history.'
    }
    }
} catch {
    Write-Host ('Launcher error: ' + $_.Exception.Message) -ForegroundColor Red
    $exitCode = 1
} finally {
    if (-not $NoPause) { [void](Read-Host 'Press Enter to close') }
}
exit $exitCode
