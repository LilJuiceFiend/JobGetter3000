# JobGetter3000 — Pass 1: Model routing foundation

This is a development branch, not a live application deployment. Original ApplyPilot AGPL licensing and CLI are preserved. No candidate information is included in source control.

## Behavior and limits

Enable the new path with JOBGETTER_ROUTING=1. Scoring uses batches of up to five postings, validates exact job IDs and strict score shape, retries malformed batches as individual jobs, and commits only successful results. Old scores are not rewritten by normal scoring; prior score-zero records remain until explicitly reviewed. The score is a preliminary fit assessment, not a verified eligibility decision. Weighted scoring, hard constraints, discovery filtering and canonical deduplication are Pass 2 work.

Set GEMINI_API_KEY in the process environment (or use the existing LLM_API_KEY only when LLM_URL is the exact Gemini compatibility endpoint). Cloud scoring additionally requires JOBGETTER_CLOUD_SUMMARY, the path to a manually reviewed anonymized candidate facts text file. Do not include a name, email, address, phone, employer-sensitive information, credentials, health or demographic details. The approved text and posting excerpts are sent to Google when enabled; review Google's data terms first. Without that file all scoring is local. Do not point the variable at the original resume. The legacy LLM client uses loopback Ollama in routing mode, including private generation tasks. Local model defaults to jobgetter:latest, configurable with JOBGETTER_LOCAL_MODEL. JOBGETTER_LOCAL_URL must be an HTTP loopback endpoint.

Cloud routing: 3.5 Flash Lite, then 3.1 Flash Lite, then local. Hydrogen review route is implemented but not automatically invoked. Decision 1 is deferred because the chat endpoint returned 404; 3.8 Flash is not used in this pass. Limits reflect the observed account dashboard, not a promise from Google. The ledger conservatively shares 15 requests/minute and 250k estimated tokens/minute across cloud models, limits Hydrogen to 5 requests/minute, and reserves 500 requests per rolling 24 hours for each Flash Lite model and 20 for Hydrogen. Reservations persist across restarts, including failures. External API use is not tracked and actual provider quotas prevail. 429s cause model cooldown; a bounded wait or local fallback avoids retry storms. The ledger contains timestamps/model/token estimates, not prompts. No paid endpoint is intentionally selected; use an unbilled project and confirm its limits.

Exact application URL lookup now preserves the query, accepts untouched NULL states, rejects already applied/in-progress jobs, checks minimum score and attempt caps, and rejects ambiguous eligible matches. Browser execution (including prompt generation) is explicitly blocked by the CLI in opt-in routing mode pending Pass 4. Legacy behavior remains when routing is disabled. This is not authorization to run browser applications yet. Upstream browser execution and generated materials remain unaudited, including permission bypass. Do not run apply, tailor, cover or all until the appropriate passes have been reviewed.

## Isolated validation (Windows PowerShell)

Do not run concurrently with the existing launcher. Clone into a new directory; do not replace the installed package or alter its database. Run commands from an existing PowerShell session with the Gemini key already configured, or omit cloud settings for local-only testing.

    git clone --branch chatgpt/pass-1-model-routing https://github.com/LilJuiceFiend/JobGetter3000.git C:\JobGetter3000-pass1
    Set-Location C:\JobGetter3000-pass1
    & "$env:LOCALAPPDATA\JobEngine\.venv\Scripts\python.exe" -m venv .venv
    & .\.venv\Scripts\python.exe -m pip install -e '.[dev]'
    & .\.venv\Scripts\python.exe -m pytest tests/test_jobgetter_pass1.py -q

For an isolated benchmark, set APPLYPILOT_DIR to a new folder for quota accounting. Set JOBGETTER_CLOUD_SUMMARY to an explicitly approved file outside the repository; if absent, a local resume.txt in that isolated directory is required. The benchmark opens the original job DB read-only and prints old/new scores, timing, requests and failures. It does not submit or write job scores.

    $env:JOBGETTER_ROUTING = '1'
    $env:APPLYPILOT_DIR = "$env:LOCALAPPDATA\JobEngine-pass1"
    $env:JOBGETTER_LOCAL_MODEL = 'jobgetter:latest'
    & .\.venv\Scripts\python.exe -m applypilot.jobgetter_benchmark --db "$env:LOCALAPPDATA\JobEngine\data\applypilot.db" --limit 20

Do not benchmark while the old process is writing to the database. Review the sampled jobs manually before accepting the scoring strategy. A candidate fact file is intentionally not generated or committed. No full-job performance target is verified yet. Offline CI uses mock HTTP responses and temporary databases, not real credentials, job submissions or the live Gemini API.

## Subsequent passes

2: search source and location improvements, deterministic filters, calibrated weighted matching, duplicates and benchmark labels.
3: verified claims and safe resume generation, no invented metrics/skills; original resume fallback.
4: restricted browser execution, explicit screening rules, duplicate submission prevention, verification, human approval where required.
5: launcher, persistence, budgets, reporting and recovery.
6: end-to-end regression, deployment and real-world validation.

No existing installation, job database or application state is modified by this PR. Do not merge automatically.
