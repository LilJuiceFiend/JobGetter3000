# Pass 6.5 — Windows migration and operational acceptance

## Evidence and scope

Reviewed Pass 6.4 handoff in full, merged PR #13 and its final-head regression
run 49127679630 (Python 3.11/3.12 and Windows launcher syntax jobs succeeded).
Main at 25e08289ca9ec747041f041223993d0cda97227d includes Passes 1–6.4.
Historical public discovery experiment: 38.76 s, 19/20 successful sources,
195 unique postings, 111 duplicates avoided. Only 16 of 428 employer boards
were attempted; this is neither a candidate-fit result nor a Windows benchmark.
Prior form probes were blocked; no employer submission coverage is established.

Local clone in the development environment is blocked by DNS. The new
migration CI is synthetic; real Windows installation and local model testing
are required. No user data or keys are needed in GitHub, no real applications
are submitted in this pass.

## Install side by side

Close every existing JobEngine launcher, browser workflow, CLI and worker;
do not use both databases for live application tracking. Confirm no legacy
process is writing. A matching snapshot is not proof that every process is
closed. Ensure sufficient free disk space for a raw copy, standalone SQLite
backups, working data, separate Python environment and optional browser.
Use local non-synced storage. Do not use a junction or symlink for these paths.

Use the existing C:\JobGetter3000 checkout if it is already Git-managed and clean; fetch the reviewed branch without overwriting local changes. Otherwise clone into C:\JobGetter3000\source. Do not create another top-level directory. From PowerShell (review the PR first):

    git clone --branch chatgpt/pass-6.5-windows-acceptance https://github.com/LilJuiceFiend/JobGetter3000.git C:\JobGetter3000\source
    Set-Location C:\JobGetter3000\source
    ollama list
    powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\Install-JobGetterPass65.ps1 -ConfirmLegacyClosed

The installer uses Python 3.12, a new venv, and installs the reviewed
fork itself, not the PyPI ApplyPilot package. Dependency resolution and pip
check must pass. It checks the exact configured model via local Ollama
tags; if unavailable, stop and inspect the installed models. The default
is the previously configured jobgetter:latest, not a silent fallback.
Use -Model qwen3:14b only if intentionally choosing the stock model.
Optional -Python accepts an explicit Python executable; -InstallChromium
installs the test browser to an isolated location and is not required
for ordinary manual browser use. The installer creates a distinct
desktop shortcut. It does not start a search, start a submission,
change startup settings, pull a model, or overwrite any old files.

Deployment: C:\JobGetter3000\deployment
Python: deployment\runtime
Working data: deployment\data
Raw snapshot: deployment\backups\raw
Standalone SQLite snapshots: deployment\backups\sqlite
Dependency receipt: deployment\installed-packages.txt
Deployment receipt: deployment\deployment.json

If the root is a Git checkout, the installer requires the deployment directory to be ignored by it. The revised branch adds root-level exclusions for deployment/ and source/. When retaining an older parent checkout, add those patterns to its local .git/info/exclude before proceeding. The installer applies a restricted Windows ACL to the newly created deployment directory before copying private data. It refuses to proceed if the ACL command fails.

Data is read from the stopped legacy JobEngine data directory. A raw copy
includes all files and SQLite sidecars, including secrets and original source
materials. Source and snapshot hashes must match before and after migration.
The migration recovers SQLite on a writable *copy*, uses SQLite's backup API,
compares logical dumps and integrity checks, then initializes the new jobs
schema and checks every original table's rows and columns. Raw and normalized
backups are read-only files plus SHA-256 manifests: this guards accidental
writes and detects changes, not an administrator or malicious modification.
Keep an additional encrypted offline backup if hardware failure is a concern.
Never place these directories, reports, resumes, keys or launch URLs in GitHub.
The new deployment directory is restricted to the current Windows user, SYSTEM and administrators; this is not independent encryption.

The working copy excludes dotenv files, cloud-summary.txt and root browser
worker caches. The original configuration remains in the backup. Search
configuration is parsed and preserved semantically, with one explicit change:
jobgetter.operations.application_attempts is zero. YAML comments/format may
change in the active copy. Existing database scores, application rows, feedback,
approvals and original artifacts are retained; legacy absolute output paths
are historical references and are not promoted to approved materials.
Revalidate the original PDF and text in the GUI. Do not trust legacy tailored
files. Existing verified bundles must pass the ordinary current hash checks.
Normal launches require approved cloud configuration and are cloud-first, with Ollama fallback under the existing quota router. Testing is explicitly local-only with -LocalOnly or -Benchmark. Cloud setup is local and reuses a Gemini credential from the stopped legacy .env or current process when selected; otherwise enter a key at a hidden prompt. It requires explicit approval of the exact anonymized summary and unbilled project. Full resume/profile files are not acceptable summaries. The selected bytes are hash-bound and rechecked each launch. Manual review is still necessary to remove identifying information. Only the summary and public posting excerpts go to the configured cloud scoring route. The key is stored locally in an ACL-protected JSON file, not encrypted separately. Do not share this file. Discovery still retrieves public postings over the network. The old CLI is not part of this restricted acceptance path.

From the checkout:

    powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\Start-JobGetterPass65.ps1 -ConfigureCloud
    powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\Start-JobGetterPass65.ps1 -CloudProbe

The first command saves configuration; the second sends only a synthetic prompt through the real quota router and requires a Gemini response. It consumes a small request allowance, may fall back and fail, and does not transmit candidate data. A configured key is not evidence of live service availability. Daily scoring retains the existing 3.5 Flash Lite → 3.1 Flash Lite → Ollama routing and cooldowns.

## Acceptance checklist

- Verify backup before use:
  
      & "C:\JobGetter3000\deployment\runtime\Scripts\python.exe" -I .\scripts\migrate_jobgetter_pass65.py --verify-backup --backup "C:\JobGetter3000\deployment\backups"

- Inspect Ollama: ollama show --modelfile jobgetter:latest; ollama ps while
  scoring. Prior custom setup used 32768 context and temperature 0.2;
  prior observed GPU placement is not a current guarantee. No model
  configuration is changed.
- Benchmark the fixed baseline with the same stratified 20 enriched-job
  sample before live search. The tool reports old and new assessments,
  failed count, elapsed seconds and model request counts. This opens the
  normalized baseline read-only, never the old installation, and leaves
  working job scores unchanged. Benchmark output is private.
  
      powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\Start-JobGetterPass65.ps1 -Benchmark

  Exact prior per-job benchmark results were not recovered. Use this as the
  reproducible baseline, compare against human ratings, and record jobs/minute
  and failure rate. Run the separate CloudProbe and inspect actual scoring model results for cloud acceptance. Prior CI tests mock quota reservations, cooldown, fallback and restart.
- Launch "JobGetter3000 - Pass 6.5" from desktop. Confirm loopback UI opens,
  review the existing history, held outcomes, settings and count of known
  jobs. Keep automatic application budget at zero.
- Review both exact original resume source files. Inspect PDF pages visually,
  approve source only after confirming accuracy; inspect newly prepared
  PDF and cover letter, including factual correctness.
- Initiate one real search manually using the GUI. Record elapsed time,
  sources attempted/successful, unique new jobs, complete descriptions,
  newly scored jobs, relevant jobs and review time. User's target is US-based
  C#/.NET/ASP.NET/backend/full-stack work, remote or approved local locations,
  compensation floor $100k and target $120k; undisclosed salary is a review
  item rather than proof of eligibility. Preserve configured searches.
- Rate a small set of good and bad matches, compare priority and technical
  fit, verify persisted feedback and no change to hard requirements.
- Stop a run using the GUI; allow in-flight work to finish. Close server
  terminal, restart from new shortcut, verify work history and budgets.
  Verify previously applied jobs are protected and uncertain outcomes held.
  Do not create fake application history in the migrated live database.
  Manual application time should be measured only when the user independently
  chooses to apply; record a manual outcome only after actual submission.
- Acceptance is user approval after a useful daily run. This is not an
  automatic cutover; keep old installation available.

## Rollback and failed installs

Close the new GUI and its terminal. Do not delete the new directory; it may
contain new application history. For immediate rollback before any new
application activity, use the unchanged original "Start Job Engine" shortcut.
No restore operation is needed because the original data was never written.

After live use, do not blindly return to the stale old database: first
reconcile new manual/uncertain outcomes against actual employer receipts,
preserve new data with a separate stopped snapshot and decide how to merge
history. There is intentionally no automatic reverse migration or destructive
restore. For failed installs, preserve the partial runtime and backup for
diagnosis; move the whole failed directory aside only after closing processes
and independently verifying backup, then retry from a clean target. If an
incomplete install created a shortcut, remove or rename that exact new
shortcut manually; never remove the old one. A corrupt or incomplete source
snapshot must not be used as a successful backup.

## Open gates

New dependency installation (including JobSpy resolver), PowerShell launcher
execution, actual Windows filesystem/reparse behavior, model availability,
live throughput, PDF appearance, real search yield and review usability need
local acceptance. CI does not execute the actual installer on user data.
Do not merge or replace the legacy installation automatically.
