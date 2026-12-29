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
$runtimeLock = $null
$exitCode = 1
$stage = 'initial checks'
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
function Invoke-Checked([string]$Exe, [string[]]$Arguments) {
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Exe failed (exit $LASTEXITCODE)." }
}
function Test-ReadyRelease([string]$Release) {
    Assert-NoReparse $Release
    Assert-NoReparse (Join-Path $Release "browsers")
    $pythonExe = Join-Path $Release 'venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $pythonExe -PathType Leaf) -or
        -not (Test-Path -LiteralPath (Join-Path $Release 'launch.py') -PathType Leaf)) { return $false }
    $env:PLAYWRIGHT_BROWSERS_PATH = Join-Path $Release 'browsers'
    & $pythonExe -I -m applypilot.readiness verify-browser --release $Release | Out-Host
    return ($LASTEXITCODE -eq 0)
}
function Install-ReadyBrowser([string]$PythonExe, [string]$Release) {
    $env:PLAYWRIGHT_BROWSERS_PATH = Join-Path $Release 'browsers'
    Invoke-Checked $PythonExe @('-I','-m','playwright','install','chromium')
    Invoke-Checked $PythonExe @('-I','-m','applypilot.readiness','browser-smoke','--release',$Release)
}
function Publish-ReadyRelease([string]$Temp, [string]$Receipt, [string]$Previous, [string]$Release) {
    if (-not (Test-ReadyRelease $Release)) { throw 'Staged browser readiness failed; deployment receipt not changed.' }
    if (Test-Path -LiteralPath $Receipt) { [IO.File]::Replace($Temp,$Receipt,$Previous) }
    else { [IO.File]::Move($Temp,$Receipt) }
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
        # Only an empty bootstrap directory or a zero-byte launcher lock is
        # recoverable automatically. Any other file may be private data.
        $entries = @(Get-ChildItem -LiteralPath $root -Force)
        if (@($entries | Where-Object {
            $_.Name -cne 'launcher.lock' -or $_.PSIsContainer -or
            ($_.Attributes -band [IO.FileAttributes]::ReparsePoint) -or $_.Length -ne 0
        }).Count) {
            throw 'Existing partial deployment contains files beyond the empty launcher lock. Preserve it and inspect; no data overwritten.'
        }
    }
    $old = Join-Path $env:LOCALAPPDATA 'JobEngine\data'
    if ($first) {
        if (-not (Test-Path -LiteralPath (Join-Path $old 'applypilot.db') -PathType Leaf)) {
            throw 'Original JobEngine database not found. No migration performed.'
        }
        $stage = 'Ollama preflight'
        Write-Host "Checking local Ollama model $Model before migration..."
        Assert-OllamaModel $Model
        if ((Read-Host 'Close old Job Engine and all its workers. Type CLOSED to confirm') -cne 'CLOSED') {
            throw 'Migration cancelled.'
        }
        $stage = 'deployment directory and lock'
        if (-not (Test-Path -LiteralPath $root)) {
            [void](New-Item -ItemType Directory -Path $root)
        }
    }
    $stage = 'deployment lock'
    Assert-NoReparse (Join-Path $root 'launcher.lock')
    $lock = [IO.File]::Open((Join-Path $root 'launcher.lock'),'OpenOrCreate','ReadWrite','None')
    if ($first) {
        # Recheck under the exclusive lock in case another installer ran.
        $entries = @(Get-ChildItem -LiteralPath $root -Force)
        if (@($entries | Where-Object { $_.Name -cne 'launcher.lock' }).Count -or $lock.Length -ne 0) {
            throw 'Deployment changed during preflight. Preserve it and retry only after inspection.'
        }
        $stage = 'private deployment ACL'
        $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
        Invoke-Checked 'icacls.exe' @($root,'/inheritance:r','/grant:r',('*'+$sid+':(OI)(CI)F'),'*S-1-5-18:(OI)(CI)F','*S-1-5-32-544:(OI)(CI)F')
    }
    # A child GUI may survive termination of its PowerShell launcher. Its own
    # OS lock prevents an installer from proceeding even if launcher.lock is free.
    Assert-NoReparse (Join-Path $root 'runtime.lock')
    $runtimeLock = [IO.File]::Open((Join-Path $root 'runtime.lock'),'OpenOrCreate','ReadWrite','None')
    $previous = $null
    if (-not $first) {
        $previous = Get-Content -LiteralPath $receipt -Raw | ConvertFrom-Json
        if (-not (Test-Path -LiteralPath (Join-Path $data 'applypilot.db') -PathType Leaf)) {
            throw 'Existing working database missing; will not migrate stale legacy data.'
        }
        if (-not $PSBoundParameters.ContainsKey('Model')) { $Model = $previous.model }
    }
    $stage = 'Git source verification and update'
    Write-Host 'Checking approved source...'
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
    $stage = 'Ollama model check'
    Write-Host "Checking local Ollama model $Model..."
    try { Assert-OllamaModel $Model } catch { Write-Warning "Local model unavailable; install may proceed, but local inference requires Ollama." }
    if ($previous -and $previous.commit -eq $commit -and $previous.model -eq $Model -and
        $previous.PSObject.Properties.Name -contains 'release') {
        $existing = Join-Path $root $previous.release
        if ($previous.release -match '^releases\\[a-f0-9]{12}-[0-9]{8}-[0-9]{6}-[a-f0-9]{8}$' -and
            $previous.PSObject.Properties.Name -contains 'readiness' -and $previous.readiness -eq 1 -and
            (Test-ReadyRelease $existing)) {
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
        $stage = 'Python virtual environment'
        Write-Host 'Creating isolated Python runtime...'
        if ($Python) { Invoke-Checked $Python @('-m','venv',$venv) }
        else { Invoke-Checked 'py' @('-3.12','-m','venv',$venv) }
        $exe = Join-Path $venv 'Scripts\python.exe'
        $stage = 'Python dependency installation'
        Write-Host 'Installing reviewed package and dependencies...'
        Invoke-Checked $exe @('-I','-m','pip','install',($source+'[discovery,gui]'))
        Invoke-Checked $exe @('-I','-m','pip','check')
        Copy-Item -LiteralPath (Join-Path $source 'scripts\launch_jobgetter_pass65.py') -Destination (Join-Path $release 'launch.py')
        Copy-Item -LiteralPath (Join-Path $source 'scripts\migrate_jobgetter_pass65.py') -Destination (Join-Path $release 'migrate.py')
        Copy-Item -LiteralPath (Join-Path $source 'scripts\snapshot_jobengine.py') -Destination (Join-Path $release 'snapshot.py')
        $stage = 'Runtime import validation'
        $env:APPLYPILOT_DIR = $data
        $env:JOBGETTER_ROUTING = '1'
        Invoke-Checked $exe @('-I','-c','import applypilot.jobgetter_gui, applypilot.jobgetter_benchmark')
        $stage = 'Pinned Chromium provisioning and offline smoke'
        Install-ReadyBrowser $exe $release
        $stage = 'Data migration or upgrade snapshot'
        Write-Host 'Validating private data backup...'
        if ($first) {
            Invoke-Checked $exe @('-I',(Join-Path $release 'migrate.py'),'--source',$old,'--data',$data,'--backup',(Join-Path $root 'backups'),'--confirm-closed')
        } else {
            # Snapshot current data, not the stale original installation.
            $snap = Join-Path $root ('updates\' + $stamp)
            Invoke-Checked $exe @('-I',(Join-Path $release 'snapshot.py'),$data,$snap)
        }
        & $exe -I -m pip freeze | Set-Content -LiteralPath (Join-Path $release 'installed-packages.txt') -Encoding UTF8
        if ($LASTEXITCODE -ne 0) { throw 'Dependency receipt failed.' }
        $stage = 'Deployment receipt publication'
        $temp = Join-Path $root ('deployment-' + $stamp + '.json')
        @{commit=$commit;model=$Model;release=$relative;readiness=1;created=(Get-Date).ToString('o')} |
            ConvertTo-Json | Set-Content -LiteralPath $temp -Encoding UTF8
        Publish-ReadyRelease $temp $receipt (Join-Path $root ('previous-' + $stamp + '.json')) $release
    }
    # The old desktop shortcut remains available. Only manage our stable name.
    $stage = 'Desktop shortcut'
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
    Write-Host ('Installation stopped during '+$stage+': '+$_.Exception.Message) -ForegroundColor Red
    Write-Host 'Do not delete the old installation or any private backup.'
} finally {
    if ($null -ne $runtimeLock) { $runtimeLock.Dispose() }
    if ($null -ne $lock) { $lock.Dispose() }
    if (-not $NoPause) { [void](Read-Host 'Press Enter to close') }
}
exit $exitCode
