# JobGetter3000 — Pass 5.1: Local graphical workspace

Pass 5.1 replaces the default test shortcut's console-first experience with an interactive local web application. The existing daily runner, review console, guarded application workflow, SQLite state, and static reports remain usable. Pass 5 CI succeeded before this branch was created.

## Architecture

Python FastAPI + Uvicorn, plain HTML/CSS/JavaScript, SQLite, and the existing Playwright workflow. No Node build, external CDN, remote server, telemetry or new database. The launcher starts a server bound to 127.0.0.1 on a dynamically selected port and opens the default browser. A cryptographically random per-process session token is delivered through the launch URL fragment, removed from the visible URL, and kept in tab session storage. Private API requests require that token. Exact Host and write-origin checks reject cross-site requests; API docs and CORS are disabled. Response headers prevent caching, framing and external script/style connections. Static files are explicit named assets; arbitrary file paths are not exposed. The private launch URL in the terminal must not be shared. This is for a trusted local computer, not a security boundary against malware or another user with access to the same account. Never expose the port through a tunnel or LAN binding.

The GUI starts no search or submission merely by loading. Press Run daily search to begin. A single worker serializes operations; the existing filesystem process lock coordinates with guarded CLI operations. Status polls report stage-level progress and the last completed snapshot. They do not claim newly discovered/scored jobs before refresh. Stop requests take effect between daily stages; an active network/model call can take time to return. Closing the browser tab does not stop the local server. Close the launcher terminal (prefer Ctrl+C) to stop the server; it requests cancellation and waits for the worker. No persistent scheduled task or background service is installed.

## Screens

- Overview: inventory counts, daily allowance bars, next-action counts, recent runs, run/refresh/stop controls.
- Job review: searchable, filterable cards from the bounded review queue, details including stored posting/score reasoning and verified resume/cover text when available, explicit inspection, reviewed submission, manual employer links, manual application recording, dismissal, deferral and restoration.
- Applications: searchable recent ledger and legacy applied records, unresolved attempts, explicit reconciliation and recovery.
- Discovery sources: registered candidates, actual attempts, successes in the last 24 hours, and new-job counts.
- Settings & approvals: edit daily work limits, original-only resume approval and cover style, and edit the local approved-answer JSON with explicit attestation.

The UI preserves the distinction between high score, material readiness, eligibility for inspection, and permission to submit. It does not enable additional ATS adapters. It shows only the configured number of review items and up to 500 recent records for each history category; searching filters the displayed inventory rather than querying the entire database.

Settings writes validate the same limits as the CLI, check the current YAML hash and retain an exact backup before replacing the operations section. YAML serialization preserves other parsed values, but may change formatting and remove comments; the backup is retained under jobgetter-private/operations/config-backups. The GUI only edits operations settings, not discovery queries or secrets. Do not externally edit the YAML concurrently.

The resume screen reads the fixed local resume.txt and resume.pdf, offers the original PDF for download/review and binds approval to both file hashes. It explicitly approves the original-only path, not an inferred claims library. Use the Pass 3 CLI for optional claim-group reordering; reapproving through the GUI replaces the active approval with an original-only approval. The approved-answers editor uses the existing strict schema and explicit user attestation. No password fields, fabricated answers, or automated consent/EEO responses are added.

## Submission safeguards

Review & submit starts a fresh guarded inspection. The existing Pass 4 logic presents actual current posting, score assessment, verified material text and file paths, and exact answers. The GUI shows that review in a modal, binds the response to a unique one-use nonce, and requires typing the exact requisition confirmation. The pending review expires in three minutes; cancel or an expired review sends no application. Private review text is held only in process memory while pending, not written to history. A confirmed submission is still subject to the existing revalidation, ledger reservation, daily attempt cap and single permitted POST. Once a confirmed click is in progress it cannot be recalled. Unknown or unsupported forms remain manual; uncertain outcomes remain blocked until reconciled. The ordinary daily runner cannot submit applications. All earlier source/permission and eligibility caveats apply.

## Launching (isolated environment)

Use only after review and Pass 6 validation. The installer adds the optional gui dependency group to the existing isolated venv and preserves the current JobEngine installation.

    powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\Install-JobGetterLauncher.ps1 -CreateShortcut -InstallChromium

If the test shortcut already exists, do not overwrite it automatically; reinstall without CreateShortcut and the existing shortcut invokes the updated launcher if it points to this checkout. Default data remains %LOCALAPPDATA%\JobEngine-pass5. Prepare reviewed local data and approvals as documented in Pass 5. No existing user data is copied by the installer.

Direct launch from the isolated checkout:

    $env:APPLYPILOT_DIR = "$env:LOCALAPPDATA\JobEngine-pass5"
    $env:JOBGETTER_ROUTING = '1'
    & .\.venv-jobgetter\Scripts\python.exe -m applypilot.jobgetter_gui

The launcher accepts -Console to retain the prior CLI/report workflow. No graphical display is required on a remote server because this is not intended to be hosted remotely.

## Validation and limitations

CI is configured to run prior suites plus API authorization, stale settings, confirmation expiry/single-use, worker serialization and a real Chromium UI test against a synthetic local server. Windows PowerShell parsing remains included. Actual rendered appearance on the user's Windows browser, real live job form compatibility, performance, GUI approval setup and deployment are still Pass 6 work. No live job data, credentials, real applications or local installation changes are made by this PR. The implementation uses conservative stage-level progress rather than per-request progress. No unattended bulk submissions, desktop-native executable or public deployment.

Pass 6 should be an independent audit: verify both PRs, CI, package assets, localhost/session security, concurrency and cancellation, real isolated Windows launcher behavior, source yield, throughput, and read-only form tests before any actual application or production deployment. Only the owner merges PRs.
