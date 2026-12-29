# Pass 8.5 — provider-specific application qualification

Base: merged Pass 8.4.1, main at `536bc793c638671fbe9b18d18d3f2735356778d4`.
The prior Windows and offline CI checks passed. Pass 8.5 is a synthetic
adapter qualification step, not permission to apply to real employers, not
a live ATS compatibility claim, and not a release decision.

## Capability and scope

| Provider / route | Isolated fixture variants | Out of scope |
| --- | --- | --- |
| Greenhouse | Canonical job-board host, and legacy board URL alias resolving to the canonical host; numeric requisition; native POST on exact posting or its /apply path | Custom domains, embedded/JS forms, authentication, employer-specific questions not in the approved plan |
| Lever US | Exact UUID, US posting API, separate /apply form, same-posting native POST, full-name and CV labels, explicit synthetic annual pay | Arbitrary redirects, custom widgets, external forms |
| Lever EU | Separate EU host, API, approval and requisition identity; same native constraints as US | Cross-region substitution, automatic consent or unsupported disclosures |
| Workday, iCIMS, BambooHR, Ashby, SmartRecruiters | Host-family label only, manual route | No new browser adapter, automated POST or permission assumption |
| LinkedIn, Indeed, Dice, Monster and other boards | Informational/manual unless a distinct exact supported employer application link is provided | No job-board automation, login, CAPTCHA bypass, API submissions or arbitrary browser agent |

The review queue and report distinguish exact fixture-covered native adapters
from manual destinations and conflicting requisitions. A local provider:tenant
approval is reported separately as recorded or still required; it is not
independent proof of employer permission. A recognized domain or discovery
source does not grant permission. The inventory is versioned and read-only;
it cannot authorize browser activity, mutate approvals, change review
decisions, alter application eligibility or turn on unattended operation.
The existing workflow still requires explicit permission, an exact reviewed
posting, verified materials and answers, and one human-confirmed submission
with a transactionally reserved identity and allowance.

## Changes to fail closed

- Require both Lever hosted and apply links from the read-only posting API
  to match the exact stored route, including region; a missing apply URL
  requires manual review. A correct link must not hide a mismatched second
  link. Reject malformed/credential-bearing HTTPS destinations, including
  empty userinfo.
- Confirmation must remain on the exact provider origin and requisition
  path. Unqualified query and fragment receipt variants are not recognized;
  a supported receipt with provider-specific query data would require a
  separate fixture and review. This may create additional uncertain results
  rather than making unjustified successful-submission claims.
- Keep one guarded native navigation POST, blocking all other methods,
  off-origin requests, extra POSTs and body-preserving redirects. Refuse
  CAPTCHA/sign-in, unsupported actions/controls, unknown required answers,
  attestations, hidden required fields, validation failures and form drift.
- The existing redacted receipt observation binds the route key, POST count
  and status, mode (direct or explicit follow-up GET), expected-location
  evidence, time and hash of an affirmative heading. Tests confirm all of
  these invariants on positive fixture submissions and quarantine ambiguous
  observations. This is evidence of the browser's observation, **not** an
  independent provider receipt identifier or proof of live delivery.

## Qualification procedure

Run in a clean checkout using pinned Playwright from pyproject.toml:

```shell
python -m pip install -e '.[dev,gui]'
python scripts/simulate_applications.py
python -m playwright install chromium
python scripts/simulate_applications.py --browser
```

The control-port matrix executes the production workflow, exact public GET
verification, plan, form validation, interceptor, ledger, and duplicate
guards with a synthetic HTTP transport and isolated temporary database. The
Chromium matrix uses real DOM controls, uploads synthetic PDF bytes verified
against the fixture bundle, the production interception logic and a rejecting
loopback proxy, with no real employer traffic. CI runs that suite in a
loopback-only namespace on Linux and in the isolated browser setup on
Windows. The fixtures are authored synthetic examples, not recordings of
current vendor HTML; support for real forms (including JavaScript-dependent
forms) and actual employer/platform permission remains unverified.

Local verification: full regression **362 passed, 76 skipped**, with two
existing dependency deprecation warnings. Of the skipped cases, 68 are the
expanded Chromium matrix; the matching Chromium binary was unavailable and
the download returned HTTP 403 in this environment. The Linux and Windows
GitHub Actions browser checks are required before accepting this pass.

No data migrations, historical rescoring, real applications, model calls,
credential use or changes to daily caps are required. The autonomy policy
remains raw fit >= 9.5/10, no more than 50 applications per day, remote
annual salary >= $110,000, remote contract/1099 >= $60/hour, disclosed
compensation only, and priority for postings under 24 hours. All US
locations are eligible for remote work and reasonably compensated business
travel up to twice annually. Existing geographic map and corrections remain
unchanged: white permits relocation/on-site, yellow requires excellent
public transit without driving, red and black prohibit relocation and
regular on-site. New England generally eligible; Long Island and dense NYC
metro, Philadelphia, DC metro and Detroit red; Chicago yellow. Proposed
white $65/hour and yellow $72/hour thresholds remain unapproved/configurable.
No real unattended submission is enabled.

## Next gate: Pass 8.6 shadow run

Run plan generation only, using permitted listings and review decisions,
without real form submission. Assess at least 100 representative plans
(subject to available jobs), including unsupported/manual providers; report
the denominator, hard-gate false positives, duplicate/uncertain handling,
missing facts, coverage per provider, freshness distribution and user review
disagreements. Do not interpret lack of failures on a small sample as proof
of readiness. Preserve the exact scope of approvals and seek separate
explicit release approval after evidence is reviewed (Pass 8.7).
