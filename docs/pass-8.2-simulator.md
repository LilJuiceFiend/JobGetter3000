# Pass 8.2 — SIMULATED application testing and receipt observations

**No real submission or unattended activation.** This pass adds an isolated test harness, not a production worker. Pass 8.1 eligibility screening stays separate from application authorization. Continue to use the existing human-reviewed application flow; the user-approved 50/day autonomy ceiling is not yet a production transactional limit.

## Run it

From the repository root, in the development Python environment:

```powershell
python -m pip install -e ".[dev,gui]"
python scripts/simulate_applications.py
```

Optional actual browser matrix, after installing the Playwright browser:

```powershell
python -m playwright install chromium
python scripts/simulate_applications.py --browser
```

The installation commands download dependencies/browser binaries; the **simulation run** uses only fixture responses and a disposable local data directory. Every run is marked SIMULATED. It creates synthetic résumé/PDF, answers, requisition and SQLite records in temporary directories, then discards them. The script sets a fresh `APPLYPILOT_DIR`, drops model/application environment variables, and does not read a résumé, profile, cookies, employer credentials, personal Chrome profile or application history from the candidate's workstation. No LLM, email, or employer API is contacted. No production DB or application quota is touched.

## What is actually exercised

The fixed synthetic tenant/requisition uses ATS-shaped URLs solely to exercise the exact existing route parser and posting verification. The API client is an HTTPX MockTransport that asserts exact GET-only destination; no default transport or fallback. A fixture Route port calls the production `NativeBrowser._intercept`, implementing only fetch/fulfill/abort using predetermined fixture responses. Unknown destinations fail closed. The synthetic ControlPage/Control port drives the actual plan, fill, single-POST submit, observation, workflow and durable ledger; it is **not** a real DOM/browser test. Browser mode instead uses actual Chromium controls, the same production adapter and interceptor, the same fixture-only response transport, and an explicit loopback proxy that rejects every network request (no upstream connection). JS/service workers remain disabled as in production. The browser test uses exact synthetic file bytes and text controls, confirms multipart request type and checks fields when CDP exposes them; it never retains the submission body. CDP may omit file bytes, so presence of a file in the outgoing multipart request is not independently certified by the synthetic response transport.

CI runs the complete simulator matrix in a Linux network namespace containing only loopback after installing its dependencies; the namespace is separate from the general offline regression job steps. This is an additional OS-level egress boundary. Running the script on Windows/local machines uses the same in-process transport, rejecting proxy and host resolver rules, but does not set up an OS firewall or namespace. The harness has no arbitrary URL, candidate profile, input form or live-submit setting.

| Scenario | Expected result |
|---|---|
| Preview; cancelled confirmation; posting drift before/after review | Zero POST; no new application |
| Known form with exact approved values/file | Exactly one synthetic POST; confirmed heading recorded in fixture DB |
| Same-requisition 303 receipt redirect | Exactly one POST then an explicit fixture GET |
| Generic thank-you, heading paired with error or visible form, HTTP validation failure, 429, lost response | Uncertain; never count as applied or retry automatically |
| 302/303 redirect to another job or domain, 307 redirect, missing receipt | Uncertain; no redirected POST or external response fetch |
| Unknown/sensitive/consent/hidden required field, CAPTCHA, malicious destination, instruction-like question | Review required; zero POST |
| Native validation failure and changed form plan | Review required; zero POST |
| Pre-click POST, background POST, second POST, off-origin GET, wrong requisition and PUT | Rejected by production interceptor |
| Reservation and submitting state across reopen/recovery | Held as reserved_recovered/uncertain; quota stays charged, no false applied state |
| Invalid redacted receipt | Ledger transaction rolls back; no application marked applied |

The matrix also covers legacy receipt-table migration and preservation of history. Scope is fixture Greenhouse-shaped native forms; this does not qualify live Greenhouse, Lever, Workday or any other employer adapter. Pass 8.3 will exercise actual concurrent reservations, process leases/kill switch and injected process crashes at durable boundaries; 8.4 will verify actual Windows/browser provisioning; 8.5 qualifies more provider-specific variants. Shadow operation and a separate explicit live release decision still follow.

## Redacted receipt observations

New additive table `jobgetter_application_receipts` links one observation to an existing application attempt. In the native browser path, evidence is committed atomically with either submitted or uncertain, never as a standalone applied marker. The bounded ledger report exposes the latest 50 observations. It records:

- version and canonical route/requisition identity
- UTC observation timestamp
- allowed POST count (0/1) and response status when known
- direct versus explicit redirect GET
- whether the final location matches the expected requisition
- SHA-256 of a recognized fixed confirmation heading (not arbitrary page text)
- outcome: confirmed_heading, unconfirmed or interrupted

No HTML, raw heading/payload, answer values, URL query, upload content, token, receipt screenshot or candidate identifier is retained. A recognized heading alone is not independent provider verification. Positive observation requires exactly one allowed POST, accepted status, expected location and a recognized confirmation heading without challenge, visible form, frame or error. Missing/malformed evidence stays uncertain and holds deduplication. A crash before persistence may have no observation at all; the durable submitting state still blocks retries. Existing historical/manual application records remain valid and are not assigned invented observations. The original human challenge remains unchanged. No real applications are made by the simulator.

## Verification

Local Linux/Python 3.12 offline suite and simulator counts are recorded in the pull request. Real Chromium fixtures are explicitly optional locally and enabled in CI. The execution environment's Chromium executable is missing; the matching Playwright browser download was blocked, so the real browser/OS-network-namespace matrix is **not locally verified**. Do not treat a passing control-port fixture as proof of Playwright DOM compatibility or a real employer receipt.
