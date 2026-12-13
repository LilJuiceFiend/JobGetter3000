# JobGetter3000 — Pass 5: Daily operations and review

Pass 4 passed the regression suite, including synthetic Chromium interaction, and the owner merged PR #5. This pass connects the existing components without deploying to the current Windows installation or submitting applications.

## What the launcher does

One interactive run performs due discovery, bounded direct-employer enrichment, scoring and verified material preparation. It records each stage and its work allowance, keeps successful prior work, and writes a local HTML and JSON report. The review console follows the report. No daily-run code path submits an application. All reviewed submission still uses the Pass 4 guarded workflow, exact approved employer route, current verified materials, and explicit per-job confirmation.

The default local-day limits are:
- 2 discovery cycles that actually attempt sources, with at most one cycle per launcher invocation. Each cycle retains Pass 2.1's separate employer cap and soft time budget.
- 40 direct employer enrichment attempts.
- 200 scoring job attempts.
- 40 material preparation attempts.
- 30 guarded application reservations, including an attempt that ends in review-required or uncertainty. Manual application records do not consume this automatic-attempt budget.
- 60 scored review items shown, minimum score 8.

These are limits, not promised yield or performance. Work budgets apply to the daily orchestrator, not the legacy direct stage commands; the guarded submission reservation cap applies at the ledger. Gemini request/token limits and provider cooldowns still apply separately. The calendar day is the local machine's timezone. Stages reserve work before starting and settle unused capacity after a known result. If interrupted, the reservation stays charged rather than risking an overrun; the next launcher run marks stale running stages interrupted. The OS lock prevents concurrent daily runs and guarded application CLI calls using the same data directory. Do not run independent legacy pipeline commands against that data directory concurrently.

The daily runner uses direct Greenhouse/Lever public GET enrichment for exact recognized job links only. It does not invoke the legacy arbitrary-site scraper. Unknown routes and incomplete listings remain visible in the report, not scored from invented descriptions. It honors persisted provider cooldowns. Supported enrichment is not universal; JobSpy listings without full descriptions or direct supported employer links may require manual follow-up. Missing resume/approval prerequisites are reported rather than treated as a completed stage.

## Configuration

Merge into the existing local searches.yaml; preserve existing queries, source preferences, and configuration.

    jobgetter:
      operations:
        discovery_runs: 2
        enrichment_jobs: 40
        scoring_jobs: 200
        material_jobs: 40
        application_attempts: 30
        review_items: 60
        min_score: 8

Zero disables a work stage or application reservations. Review item count and minimum score cannot be zero. No paid APIs are enabled by the launcher; existing explicit local/cloud routing approvals remain required. A budget is an attempt allowance, not a guarantee of cost or a hard runtime deadline. Scoring retries and splitting batches may use additional model calls within the separate model quota controls.

## Isolated Windows launcher

Do not replace the current JobEngine installation. From a reviewed checkout of this branch, run these commands when preparing the isolated test environment:

    powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\Install-JobGetterLauncher.ps1 -CreateShortcut -InstallChromium

The installer creates a repository-local .venv-jobgetter and a separate %LOCALAPPDATA%\JobEngine-pass5 data directory. It can use -Python with the full path to an existing Python interpreter (Python 3.11+), and -DataDirectory with another isolated path. It installs editable package dependencies; this uses network access and may install packages into the new environment. It does not copy personal files, database history, cloud keys, or overwrite the existing desktop shortcut. The optional shortcut is named JobGetter3000 - Test. Review the scripts before running them. No Windows scheduled task, startup entry, or background service is created.

Set up the isolated data directory explicitly with reviewed resume.txt, resume.pdf, profile.json and searches.yaml. If using prior job history, make a SQLite backup while the original program is closed (do not copy just the DB file while WAL writes are in progress). Keep original files intact. The current live deployment is a separate Pass 6 decision. Never copy secrets to Git. Use the prior Pass 3 and Pass 4 approval commands inside the isolated environment; reapprove the reviewed source if necessary and prepare current material version 2. Cloud use requires a separately reviewed anonymized summary and authorized key configuration.

    $env:APPLYPILOT_DIR = "$env:LOCALAPPDATA\JobEngine-pass5"
    $env:JOBGETTER_ROUTING = '1'
    $python = ".\.venv-jobgetter\Scripts\python.exe"
    & $python -m applypilot.jobgetter_daily status

The shortcut runs the isolated launcher with explicit data/Python paths. It opens the local report, then the interactive review console. -NoReview, -NoReport, and -NoPause are optional switches. A partial run opens a report with failures flagged; a failed/interrupted run does not open an older report as if it were current.

## Review and reporting

The local queue prioritizes scored opportunities and labels them as materials needed, manual route, answer approval needed, route approval needed, or eligible for inspection. Held duplicates and uncertain submissions remain excluded. Dismissals and deferrals apply to the exact posting snapshot and are reversible; a changed posting can reappear. The report includes incomplete unscored listing inventory separately.

Console actions: inspect, reviewed submit, open posting in ordinary browser, record a genuinely manual submission, dismiss, defer, and reconcile unresolved outcomes. The user must attest actual manual submissions and reconcile only after checking the external result. The report's eligible-for-inspection count never means applications authorized or sent.

    & $python -m applypilot.jobgetter_daily run
    & $python -m applypilot.jobgetter_daily review
    & $python -m applypilot.jobgetter_daily decision --url "EXACT_STORED_URL" --action restore

Reports are stored under jobgetter-private/operations/reports with run IDs and latest.json/latest.html. They contain local job and application history, so do not publish them. HTML is escaped and uses no scripts or external assets; HTTPS links are opened only by user action. Reports show stage outcomes and work charged, daily limits, actual discovery attempts/successes, job counts, review queue and unresolved application history. SQLite also stores run and stage history. A crash between writing files and committing the run may leave a report file from an incomplete run; the next launch treats the database as authoritative and generates a new report.

## Validation

Offline tests cover durable budgets, partial failures, lock behavior, restart without repeated work beyond allowance, reservation caps, posting-bound review decisions, safe HTML, and fixed-host enrichment. CI runs all previous suites plus these tests and parses both launcher scripts on Windows. A syntax check is not a Windows deployment test. No real job board, API, resume, browser submission, shortcut, or installed environment was exercised in this pass. Pass 6 should independently audit the repository, verify actual source yield and model throughput, test real read-only application forms and the isolated Windows launcher, then decide whether to deploy. Do not merge or deploy automatically.
