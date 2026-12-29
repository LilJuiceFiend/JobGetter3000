# JobGetter3000: permanent Windows install and start

The home directory is C:\JobGetter3000. It is not itself a Git checkout.
Keep the existing resume PDF, searches.yaml, Modelfile, and
JobGetter3000-v2.ico there. Do not delete legacy files or the old
%LOCALAPPDATA%\JobEngine installation.

## One-time adoption

After this PR is reviewed and merged, close the old Job Engine and the new
GUI (if running). In PowerShell:

    Set-Location C:\JobGetter3000
    git -C .\source pull --ff-only origin main

The source checkout must be clean and on main. If source does not exist,
clone the repository there instead. Preserve the previous root scripts
once, without overwriting any earlier backups:

    foreach ($name in @('Install-JobEngine','Start-JobEngine')) {
        $old = ".\$name.ps1"
        $saved = ".\$name.legacy.ps1"
        if ((Test-Path -LiteralPath $old) -and -not (Test-Path -LiteralPath $saved)) {
            Copy-Item -LiteralPath $old -Destination $saved
        }
    }
    Copy-Item .\source\scripts\Install-JobEngine.ps1 .\Install-JobEngine.ps1
    Copy-Item .\source\scripts\Start-JobEngine.ps1 .\Start-JobEngine.ps1
    powershell -NoProfile -ExecutionPolicy Bypass -File .\Install-JobEngine.ps1

The installer fetches main itself thereafter, refuses dirty/non-main or
unexpected repositories, and never resets local changes. It installs the
reviewed source into a new independent runtime, checks dependencies and
imports, stages matching Chromium and runs an offline browser fixture, then switches the deployment receipt only after successful
migration or update backup. Failed updates keep the old runtime selected.
First-time migration requires explicit confirmation that legacy processes
are stopped. The installer checks the local Ollama API directly (without a system proxy)
before initial migration and identifies the failed installation stage.
An empty partial deployment or one containing only a zero-byte launcher.lock
can be retried after the old engine and other installers are closed. The
installer acquires the lock and checks again before writing private data.
Any other partial directory is refused; preserve it and seek diagnosis
rather than deleting it. If the default
JobGetter3000 shortcut is already pointing elsewhere, it is preserved.
Otherwise the installer uses the existing icon if present.

## Daily use and updates

Run the JobGetter3000 desktop shortcut or Start-JobEngine.ps1. The first
normal launch prompts for a reviewed anonymized cloud summary and Gemini
credential (offers reuse of the original .env key if found), and runs a
small synthetic cloud probe before opening the GUI. If a previous summary
is present in the raw backup, its path is displayed. Cloud setup is
retained on updates. The default is cloud-first Gemini with the configured
Ollama fallback; local-only is an explicit testing mode. If cloud probe
fails, use -CloudProbe after checking the key and quotas. Configured
cloud is not proof every score uses cloud; the existing router may fall
back to Ollama. Use -ConfigureCloud to deliberately reconfigure it.

No automatic search or application submission is started by installation.
The GUI opens and waits for user action. The migration starts with
application attempts set to zero. No application budget change occurs
during updates. Optional switches for Start-JobEngine.ps1:
-LocalOnly, -Benchmark, -ConfigureCloud, -CloudProbe, -Readiness, -NoPause.
See [Pass 8.4 readiness](pass-8.4-readiness.md) for the release-scoped browser, synthetic provider checks and upgrade verification.

For later updates: close JobGetter3000, merge approved changes on GitHub,
then run Install-JobEngine.ps1 again. A shared OS lock prevents updating
while the permanent launcher holds the runtime open. Pass 8.4 also holds a Python-child runtime lock if PowerShell exits unexpectedly. The same commit and
model normally skip rebuilding only when the pinned browser is ready. A changed commit creates a new venv and
copies the runtime helper scripts; it does not depend on a mutable
checkout for everyday use. The two root scripts themselves stay stable;
if a later PR changes them, explicitly copy the reviewed versions again.
No scheduled tasks or background updater.

The active searches.yaml is in deployment\data, migrated from the actual
legacy data directory. The file at the home root is left untouched and is
not automatically re-imported during updates. All candidate files and
private configuration remain out of the source checkout.

## Data and rollback

deployment\data is the authoritative working copy after adoption.
deployment\backups contains the original raw and normalized migration
snapshots. deployment\updates contains timestamped snapshots of CURRENT
working data, including SQLite WAL recovery, application history, profile,
ratings, source approvals and credentials. Each update trial-initializes
the new jobs schema on a temporary copy and compares original rows.
The update does not write the live data; actual application startup may
perform additional migrations. Retained releases are under
deployment\releases; prior deployment receipts are also retained. Backups
use read-only files, hashes and the protected deployment directory, not
independent encryption. They consume disk space; do not casually delete.

If an update fails before publishing its receipt, the current launcher
can still use the old runtime. After using a new release, do not blindly
restore an older receipt or database; assess schema compatibility and
reconcile newer application outcomes first. Do not revert to the old
JobEngine database after new application activity without reconciliation.
Before such activity, the original .legacy.ps1 launcher can be run from
the home directory if the old installation is needed; an old desktop
shortcut pointing at the replaced root script may now start the new
software instead. The original legacy data has not been overwritten.

## Validation limits

CI checks PowerShell parsing, synthetic WAL-safe first migration, upgrade
snapshots and cloud activation, plus the existing application regressions.
Actual Git update, dependency installation, Windows shortcut and ACL
behavior, local model, cloud credentials, and real search yield require
the owner's Windows machine. No candidate data or credentials are used
in CI, and no real applications are submitted.
