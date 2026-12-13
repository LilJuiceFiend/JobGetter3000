[CmdletBinding()]
param([string]$Python = '', [string]$Model = 'jobgetter:latest', [switch]$NoPause)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$homeRoot = $PSScriptRoot
$source = Join-Path $homeRoot 'source'
$root = Join-Path $homeRoot 'deployment'
$receipt = Join-Path $root 'deployment.json'
$data = Join-Path $root 'data'
$lock = $null
$exitCode = 1
function Invoke-Checked([string]$Exe, [string[]]$Arguments) {
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Exe failed (exit $LASTEXITCODE)." }
}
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
try {
    foreach ($p in @($homeRoot,$source,$root,$data,$receipt)) { Assert-NoReparse $p }
    # This script belongs beside the user's existing files, not inside source.
    if ((Split-Path $homeRoot -Leaf) -ieq 'source' -or (Test-Path -LiteralPath (Join-Path $homeRoot '.git'))) {
        throw 'Copy Install-JobEngine.ps1 and Start-JobEngine.ps1 to the JobGetter3000 home, outside the Git checkout.'
    }
    if (-not (Test-Path -LiteralPath (Join-Path $homeRoot 'Start-JobEngine.ps1') -PathType Leaf)) {
        throw 'Copy both permanent scripts into the JobGetter3000 home first.'
    }
    $first = -not (Test-Path -LiteralPath $receipt)
    if ($first -and (Test-Path -LiteralPath $root)) {
        throw 'Existing partial deployment without a receipt. Preserve it and inspect before retrying; no data overwritten.'
    }
    $old = Join-Path $env:LOCALAPPDATA 'JobEngine\data'
    if ($first) {
        if (-not (Test-Path -LiteralPath (Join-Path $old 'applypilot.db') -PathType Leaf)) {
            throw 'Original JobEngine database not found. No migration performed.'
        }
        if ((Read-Host 'Close old Job Engine and all its workers. Type CLOSED to confirm') -cne 'CLOSED') {
            throw 'Migration cancelled.'
        }
        [void](New-Item -ItemType Directory -Path $root)
        $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
        Invoke-Checked 'icacls.exe' @($root,'/inheritance:r','/grant:r',('*'+$sid+':(OI)(CI)F'),'*S-1-5-18:(OI)(CI)F','*S-1-5-32-544:(OI)(CI)F')
    }
    $lock = [IO.File]::Open((Join-Path $root 'launcher.lock'),'OpenOrCreate','ReadWrite','None')
    $previous = $null
    if (-not $first) {
        $previous = Get-Content -LiteralPath $receipt -Raw | ConvertFrom-Json
        if (-not (Test-Path -LiteralPath (Join-Path $data 'applypilot.db') -PathType Leaf)) {
            throw 'Existing working database missing; will not migrate stale legacy data.'
        }
        if (-not $PSBoundParameters.ContainsKey('Model')) { $Model = $previous.model }
    }
    $remote = 'https://github.com/LilJuiceFiend/JobGetter3000.git'
    if (-not (Test-Path -LiteralPath $source)) {
        Invoke-Checked 'git' @('clone','--branch','main',$remote,$source)
    }
    if (-not (Test-Path -LiteralPath (Join-Path $source '.git'))) { throw 'source is not the expected Git checkout.' }
    $origin = & git -C $source remote get-url origin
    if ($LASTEXITCODE -ne 0 -or $origin -notin @($remote,$remote.Replace('.git',''),'git@github.com:LilJuiceFiend/JobGetter3000.git')) {
        throw 'Unexpected Git remote; refusing update.'
    }
    $dirty = & git -C $source status --porcelain
    if ($LASTEXITCODE -ne 0 -or $dirty) { throw 'Source has local changes. Preserve them before updating.' }
    $branch = & git -C $source branch --show-current
    if ($LASTEXITCODE -ne 0 -or $branch -ne 'main') { throw 'Source must be on main; no branch switch was made.' }
    Invoke-Checked 'git' @('-C',$source,'fetch','origin','main')
    Invoke-Checked 'git' @('-C',$source,'merge','--ff-only','origin/main')
    $commit = & git -C $source rev-parse HEAD
    if ($LASTEXITCODE -ne 0) { throw 'Could not read commit.' }
    $upstream = & git -C $source rev-parse origin/main
    if ($LASTEXITCODE -ne 0 -or $commit -cne $upstream) { throw 'Local main differs from approved origin/main.' }
    $models = Invoke-RestMethod -Uri 'http://127.0.0.1:11434/api/tags' -TimeoutSec 10
    if (-not @($models.models | Where-Object { $_.name -ceq $Model }).Count) { throw "Ollama model unavailable: $Model" }
    if ($previous -and $previous.commit -eq $commit -and $previous.model -eq $Model -and
        $previous.PSObject.Properties.Name -contains 'release') {
        $existing = Join-Path $root $previous.release
        if ((Test-Path -LiteralPath (Join-Path $existing 'venv\Scripts\python.exe')) -and
            (Test-Path -LiteralPath (Join-Path $existing 'launch.py'))) {
            Write-Host 'Already on the latest version. No data or dependencies changed.'
            $skip = $true
        } else { $skip = $false }
    } else { $skip = $false }
    if (-not $skip) {
        $stamp = (Get-Date).ToUniversalTime().ToString('yyyyMMdd-HHmmss') + '-' + [guid]::NewGuid().ToString('N').Substring(0,8)
        $relative = 'releases\' + $commit.Substring(0,12) + '-' + $stamp
        $release = Join-Path $root $relative
        [void](New-Item -ItemType Directory -Path $release)
        $venv = Join-Path $release 'venv'
        if ($Python) { Invoke-Checked $Python @('-m','venv',$venv) }
        else { Invoke-Checked 'py' @('-3.12','-m','venv',$venv) }
        $exe = Join-Path $venv 'Scripts\python.exe'
        Invoke-Checked $exe @('-I','-m','pip','install',($source+'[discovery,gui]'))
        Invoke-Checked $exe @('-I','-m','pip','check')
        Copy-Item -LiteralPath (Join-Path $source 'scripts\launch_jobgetter_pass65.py') -Destination (Join-Path $release 'launch.py')
        Copy-Item -LiteralPath (Join-Path $source 'scripts\migrate_jobgetter_pass65.py') -Destination (Join-Path $release 'migrate.py')
        Copy-Item -LiteralPath (Join-Path $source 'scripts\snapshot_jobengine.py') -Destination (Join-Path $release 'snapshot.py')
        $env:APPLYPILOT_DIR = $data
        $env:JOBGETTER_ROUTING = '1'
        Invoke-Checked $exe @('-I','-c','import applypilot.jobgetter_gui, applypilot.jobgetter_benchmark')
        if ($first) {
            Invoke-Checked $exe @('-I',(Join-Path $release 'migrate.py'),'--source',$old,'--data',$data,'--backup',(Join-Path $root 'backups'),'--confirm-closed')
        } else {
            # Snapshot current data, not the stale original installation.
            $snap = Join-Path $root ('updates\' + $stamp)
            Invoke-Checked $exe @('-I',(Join-Path $release 'snapshot.py'),$data,$snap)
        }
        & $exe -I -m pip freeze | Set-Content -LiteralPath (Join-Path $release 'installed-packages.txt') -Encoding UTF8
        if ($LASTEXITCODE -ne 0) { throw 'Dependency receipt failed.' }
        $temp = Join-Path $root ('deployment-' + $stamp + '.json')
        @{commit=$commit;model=$Model;release=$relative;created=(Get-Date).ToString('o')} |
            ConvertTo-Json | Set-Content -LiteralPath $temp -Encoding UTF8
        if ($first) { [IO.File]::Move($temp,$receipt) }
        else {
            [IO.File]::Replace($temp,$receipt,(Join-Path $root ('previous-' + $stamp + '.json')))
        }
    }
    # The old desktop shortcut remains available. Only manage our stable name.
    $desktop = [Environment]::GetFolderPath('Desktop')
    $linkPath = Join-Path $desktop 'JobGetter3000.lnk'
    $launcher = Join-Path $homeRoot 'Start-JobEngine.ps1'
    $shell = New-Object -ComObject WScript.Shell
    $link = $shell.CreateShortcut($linkPath)
    $expectedArgs = '-NoProfile -ExecutionPolicy Bypass -File "'+$launcher+'"'
    if ((Test-Path -LiteralPath $linkPath) -and $link.Arguments -ne $expectedArgs) {
        Write-Warning 'Existing JobGetter3000 shortcut points elsewhere; left unchanged. Use Start-JobEngine.ps1 directly.'
    } else {
        $link.TargetPath = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
        $link.Arguments = $expectedArgs
        $link.WorkingDirectory = $homeRoot
        $icon = Join-Path $homeRoot 'JobGetter3000-v2.ico'
        if (Test-Path -LiteralPath $icon) { $link.IconLocation = "$icon,0" }
        $link.Description = 'JobGetter3000'
        $link.Save()
    }
    Write-Host 'JobGetter3000 is installed. Open Start-JobEngine.ps1 or the JobGetter3000 shortcut.'
    $exitCode = 0
} catch {
    Write-Host ('Installation stopped: '+$_.Exception.Message) -ForegroundColor Red
    Write-Host 'Do not delete the old installation or any private backup.'
} finally {
    if ($null -ne $lock) { $lock.Dispose() }
    if (-not $NoPause) { [void](Read-Host 'Press Enter to close') }
}
exit $exitCode
