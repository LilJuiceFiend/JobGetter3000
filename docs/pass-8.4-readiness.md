# Pass 8.4 — Windows and model readiness

Base: merged Pass 8.3, main at 74e022fe87aa445b096e27afba81fb83f7543187.
This pass does not change the approved autonomy policy or enable unattended
submission. No Claude Code/MCP, personal Chrome profile, real employer form,
or candidate data is required for the readiness checks.

## Windows deployment

The permanent installer provisions Playwright 1.62.0 (exact package pin) and
its matching full Chromium and headless-shell revision in each staged release,
not the shared old browser cache. This intentionally adds a browser download
and disk space per release; no runtime browser download is automatic. Python
dependencies other than Playwright retain their existing constraints and the
installer records pip freeze. This is not a fully locked dependency graph.
The installer runs a fresh, offline, network-blocking Chromium fixture: inspect
a synthetic native form, fill one synthetic field, render a PDF. It writes
`browser-readiness.json` only after success, then snapshots current data and
revalidates the release before atomic publication. A failed update keeps the
previous deployment receipt and its data; no automatic rollback of a database
after a new release has begun running is provided. Same-commit updates skip
only a release with a valid browser readiness marker and executable paths.

The permanent launcher verifies the staged browser revision and marker. A
missing/stale marker triggers an explicit installer repair. Earlier receipts
remain usable with their former browser path so a failed upgrade does not
strand the previous runtime; they are explicitly uncertified, and should not
be used to qualify this pass. A new Python-child-lifetime kernel lock protects
the live data if the parent PowerShell process crashes and an orphan GUI still
runs. The installer acquires this lock before Git update, snapshots or release
publication. Earlier runtimes cannot acquire a lock they did not implement:
close all older windows and workers before upgrading. Never delete either
lock file while a process could own it.

## How to qualify on James's Windows computer

After merging the reviewed PR, stop JobGetter3000 and all prior workers.
From the existing permanent home (not the source checkout):

```powershell
Set-Location C:\JobGetter3000
git -C .\source pull --ff-only origin main
Copy-Item .\source\scripts\Install-JobEngine.ps1 .\Install-JobEngine.ps1
Copy-Item .\source\scripts\Start-JobEngine.ps1 .\Start-JobEngine.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File .\Install-JobEngine.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File .\Start-JobEngine.ps1 -Readiness
```

Preserve prior root scripts before replacing them if not already backed up.
The first migration still requires confirmation of closed legacy processes and
the existing local Ollama tags check. Updates and daily history/review can
proceed if Ollama is not running. The readiness switch performs the real
offline browser fixture and a synthetic strict JSON response from the configured
local model (default `jobgetter:latest`). It never pulls a model or starts a job
search. Start Ollama yourself if needed; use `ollama list` to check the selected
model. If desired, separately run the explicitly cloud-capable
`Start-JobEngine.ps1 -CloudProbe` with your previously approved cloud config.
It uses one synthetic schema fixture via the existing quota-controlled router;
a fallback to Ollama does not count as Gemini readiness. A cloud probe consumes
provider quota and can incur provider charges according to your account; it
does not transmit your summary, resume, profile or application answers. It may
try the existing approved alternate cloud model before local fallback.

## Model boundary

The probe checks a versioned JSON object and exact provider route, not model
quality or guarantees of future service. Both providers continue to use
OpenAI-compatible chat completions. Response handling rejects invalid envelopes,
multi-choice results, tool/function responses, explicit refusals, oversized
or nontext outputs, duplicate JSON keys, and NaN/infinity; task-specific
validators remain authoritative. Existing scoring fallback and bounded
retry logic are unchanged. When both providers fail, no score is invented.
Only the approved anonymized summary and public posting fields are sent to
Gemini by scoring. Permanent launcher binds the summary digest and checks it
again when read; changed content is held to local-only until reapproval.
Private resume, career facts, preference feedback and materials remain local
under the existing scoring/materials rules. No provider gets browser tools or
submission authority. Claude Code remains optional development tooling, not
a runtime requirement.

## Verification and gates

The local suite exercises synthetic HTTP response failures (timeout, quota,
auth, tool calls, malformed output, missing models, redirects), both providers
unavailable, summary drift, exact provider probes, and readiness marker/pin
verification. Windows Actions provisions matching Chromium in a fresh release,
runs real browser smoke and marker verification, tests the actual PowerShell
publication function against a staged Windows runtime (bad marker preserves
old receipt; successful replacement retains old receipt), tests a killed
Python child's runtime lock, and runs the existing simulated applications
against real Chromium and the rejecting loopback proxy. Windows and provider
checks on the actual user's PC remain necessary; no CI simulation proves live
Gemini/Ollama availability or authorization to use a real ATS.

The next engineering gate is Pass 8.5 provider-specific qualification. Keep
unattended submission off until shadow trials, reconciliation, and explicit
release approval.
