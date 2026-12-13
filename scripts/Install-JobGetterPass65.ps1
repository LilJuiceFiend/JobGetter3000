[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][switch]$ConfirmLegacyClosed,
    [string]$Model = 'jobgetter:latest',
    [string]$Python = '',
    [switch]$InstallChromium
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
if (-not $ConfirmLegacyClosed) { throw 'Close all legacy launchers, GUI, CLI and workers first.' }
$repo = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$homeRoot = 'C:\JobGetter3000'
$old = Join-Path $env:LOCALAPPDATA 'JobEngine'
$source = Join-Path $old 'data'
$root = Join-Path $homeRoot 'deployment'
$data = Join-Path $root 'data'
$backup = Join-Path $root 'backups'
$venv = Join-Path $root 'runtime'
$shortcutPath = Join-Path ([Environment]::GetFolderPath('Desktop')) 'JobGetter3000 - Pass 6.5.lnk'
function Assert-NoReparse([string]$Path) {
    $p = [IO.Path]::GetFullPath($Path)
    while ($p) {
        if (Test-Path -LiteralPath $p) {
            if ((Get-Item -LiteralPath $p -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
                throw "Reparse point not supported: $p"
            }
        }
        $parent = [IO.Directory]::GetParent($p)
        if ($null -eq $parent) { break }
        $p = $parent.FullName
    }
}
foreach ($p in @($repo,$homeRoot,$old,$source,$root,$shortcutPath)) { Assert-NoReparse $p }
if (($repo -ine $homeRoot -and $repo -ine (Join-Path $homeRoot 'source')) -or
    $repo -ieq $root -or $repo.StartsWith($root+'\',[StringComparison]::OrdinalIgnoreCase)) {
    throw 'Use the reviewed checkout at C:\JobGetter3000 or C:\JobGetter3000\source.'
}
# If the root is already a checkout, refuse to write private data unless
# its entire deployment directory is ignored by that parent repository.
if (Test-Path -LiteralPath (Join-Path $homeRoot '.git')) {
    & git -C $homeRoot check-ignore --no-index -q -- 'deployment/private-probe'
    if ($LASTEXITCODE -ne 0) { throw 'Parent checkout must ignore deployment/ before installation.' }
}
if ((Test-Path -LiteralPath $root) -or (Test-Path -LiteralPath $shortcutPath)) {
    throw 'Pass 6.5 runtime or shortcut already exists. Nothing will be overwritten.'
}
if (-not (Test-Path -LiteralPath (Join-Path $source 'applypilot.db') -PathType Leaf)) {
    throw 'Legacy data not found at the recovered path; no changes made.'
}
$commit = & git -C $repo rev-parse HEAD
if ($LASTEXITCODE -ne 0) { throw 'Cannot verify checkout.' }
& git -C $repo merge-base --is-ancestor 25e08289ca9ec747041f041223993d0cda97227d HEAD
if ($LASTEXITCODE -ne 0) { throw 'Checkout does not include reviewed Pass 6.4.' }
$dirty = & git -C $repo status --porcelain
if ($LASTEXITCODE -ne 0 -or $dirty) { throw 'Use a clean, dedicated checkout.' }
$models = Invoke-RestMethod -Uri 'http://127.0.0.1:11434/api/tags' -TimeoutSec 10
if (-not @($models.models | Where-Object { $_.name -ceq $Model }).Count) {
    throw "Requested model is not installed: $Model. Inspect ollama list and choose explicitly."
}
[void](New-Item -ItemType Directory -Path $root)
# Protect the new directory before any credentials or candidate files arrive.
$sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
& icacls $root /inheritance:r /grant:r ('*'+$sid+':(OI)(CI)F') '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Cannot secure the private deployment directory; migration aborted.' }
if ($Python) { & $Python -m venv $venv } else { & py -3.12 -m venv $venv }
if ($LASTEXITCODE -ne 0) { throw 'Virtual environment creation failed.' }
$exe = Join-Path $venv 'Scripts\python.exe'
& $exe -I -m pip install ($repo + '[discovery,gui]')
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed; no migration or shortcut created.' }
& $exe -I -m pip check
if ($LASTEXITCODE -ne 0) { throw 'Dependency check failed; no migration or shortcut created.' }
$env:PLAYWRIGHT_BROWSERS_PATH = Join-Path $root 'browsers'
if ($InstallChromium) {
    & $exe -I -m playwright install chromium
    if ($LASTEXITCODE -ne 0) { throw 'Chromium install failed.' }
}
& $exe -I (Join-Path $PSScriptRoot 'migrate_jobgetter_pass65.py') --source $source --data $data --backup $backup --confirm-closed
if ($LASTEXITCODE -ne 0) { throw 'Migration failed; preserve partial files for diagnosis. Old installation remains untouched.' }
& $exe -I -m pip freeze | Set-Content -LiteralPath (Join-Path $root 'installed-packages.txt') -Encoding UTF8
if ($LASTEXITCODE -ne 0) { throw 'Unable to record installed packages.' }
@{ commit=$commit; model=$Model; created=(Get-Date).ToString('o') } |
    ConvertTo-Json | Set-Content -LiteralPath (Join-Path $root 'deployment.json') -Encoding UTF8
$launcher = Join-Path $PSScriptRoot 'Start-JobGetterPass65.ps1'
if (Test-Path -LiteralPath $shortcutPath) { throw 'Shortcut appeared during install; refusing to replace it.' }
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($shortcutPath)
$shortcut.TargetPath = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$shortcut.Arguments = '-NoProfile -ExecutionPolicy Bypass -File "'+$launcher+'"'
$shortcut.WorkingDirectory = $root
$shortcut.Description = 'JobGetter3000 cloud-first search and review'
$shortcut.Save()
Write-Host "Installed isolated runtime: $root"
Write-Host "Backup: $backup"
Write-Host "New shortcut: $shortcutPath"
Write-Host 'Configure cloud using Start-JobGetterPass65.ps1 -ConfigureCloud before normal use.'
Write-Host 'No search or application was started. Do not run the old and new tools concurrently.'
