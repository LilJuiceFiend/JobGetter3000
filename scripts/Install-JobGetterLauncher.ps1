[CmdletBinding()]
param(
    [string]$DataDirectory = "$env:LOCALAPPDATA\JobEngine-pass5",
    [string]$Python = '',
    [switch]$CreateShortcut,
    [switch]$InstallChromium
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$repo = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$data = [System.IO.Path]::GetFullPath($DataDirectory)
$old = [System.IO.Path]::GetFullPath((Join-Path $env:LOCALAPPDATA 'JobEngine'))
if ($data.TrimEnd('\') -ieq $old.TrimEnd('\') -or $data.StartsWith($old.TrimEnd('\')+'\',[StringComparison]::OrdinalIgnoreCase)) {
    throw 'Pass 5 is isolated. Do not point this installer at the current JobEngine installation.'
}
if (-not (Test-Path -LiteralPath (Join-Path $repo 'pyproject.toml'))) { throw 'Run this script from the reviewed repository checkout.' }
$venv = Join-Path $repo '.venv-jobgetter'
$venvPython = Join-Path $venv 'Scripts\python.exe'
if (-not (Test-Path -LiteralPath $venvPython -PathType Leaf)) {
    if ($Python) { & $Python -m venv $venv } else { & py -3.12 -m venv $venv }
    if ($LASTEXITCODE -ne 0) { throw 'Virtual environment creation failed.' }
}
& $venvPython -m pip install -e "${repo}[discovery,gui]"
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
if ($InstallChromium) {
    & $venvPython -m playwright install chromium
    if ($LASTEXITCODE -ne 0) { throw 'Chromium installation failed.' }
}
[void](New-Item -ItemType Directory -Path $data -Force)
$launcher = Join-Path $PSScriptRoot 'Start-JobGetter3000.ps1'
if ($CreateShortcut) {
    $desktop = [Environment]::GetFolderPath('Desktop')
    $shortcutPath = Join-Path $desktop 'JobGetter3000 - Test.lnk'
    if (Test-Path -LiteralPath $shortcutPath) { throw 'Test shortcut already exists. Remove it yourself before recreating.' }
    $shell = New-Object -ComObject WScript.Shell
    $shortcut = $shell.CreateShortcut($shortcutPath)
    $shortcut.TargetPath = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $shortcut.Arguments = '-NoProfile -ExecutionPolicy Bypass -File "'+$launcher+'" -DataDirectory "'+$data+'" -Python "'+$venvPython+'"'
    $shortcut.WorkingDirectory = $repo
    $shortcut.Description = 'Isolated JobGetter3000 daily search and review'
    $shortcut.Save()
    Write-Host "Created: $shortcutPath"
}
Write-Host "Isolated data: $data"
Write-Host "Python: $venvPython"
Write-Host 'No existing profile, resume, database, key, or desktop shortcut was copied or replaced.'
Write-Host 'Prepare reviewed data and approvals before using the launcher. See docs/jobgetter-pass5.md.'
