# Pass 8.3 — Transactional submission safety

Depends on Pass 8.2 (PR #34). This pass does **not** enable unattended
submission. Autonomy screening (8.1) remains separate from explicit human
review, and the approved policy, geography corrections and unapproved
on-site thresholds are unchanged. No real applications were used for testing.

## Authority and daily ceiling

* GUI and CLI reviewed single-job workflows share a per-database OS-owned
  submission lease. It covers review, fill, transport and completion;
  recovery cannot acquire it while a process is alive. Closing or killing
  a process releases the lease automatically; never delete the lock file.
* SQLite reserves identity keys, attempt row, daily allowance, and a
  single-use authorization in the same immediate transaction. The token
  is random, volatile and stored only as a digest. The generation, date,
  exact posting/score provenance and approved inputs (answers, materials,
  field plan, route and policy) are bound. A new guarded reservation
  requires a binding; a submitted transition requires a durable claim.
* At the native browser network interception boundary a fresh posting GET,
  current approved files/config and a transactional claim are required
  before the one exact permitted POST. A second claim, changed/dismissed
  posting, duplicate history, stale date or stop generation fails closed.
  Browser interception still restricts method, destination and navigation.
* The effective daily ceiling is the smallest of 50, the versioned autonomy
  maximum (default 50), and the existing reviewed-attempt setting (default
  30). Counts are charged at reservation and never refunded, including
  failed, cancelled or interrupted attempts. This deliberately counts
  conservatively instead of counting only verified successes. The date is
  the machine's local calendar day; an authorization reserved yesterday
  cannot send today. Explicitly recording a manual external application
  does not consume an automated allowance, but still protects duplicates.
* The legacy unrestricted ApplyPilot launcher/Claude prompt dispatch is
  disabled, including when JOBGETTER_ROUTING is absent. Use the existing
  guarded single-job CLI/GUI, not an independent agent with browser access.

## Emergency pause and recovery

The GUI header's emergency pause is persistent and independent of the
ordinary stop-search control. It can run during an operation; preview and
search remain available. Resume requires explicit confirmation against the
current generation and only resumes reviewed single-job submissions. CLI
equivalents (with JOBGETTER_ROUTING=1):
`python -m applypilot.jobgetter_apply pause-submissions`,
`python -m applypilot.jobgetter_apply submission-control`, and
`python -m applypilot.jobgetter_apply resume-submissions --generation N --confirm`.
Every pause/resume invalidates outstanding authorization.

The point of no return is the committed claim immediately before transport.
A stop committed before it prevents the POST; after it, a request may
already be in flight and cannot be recalled. Network and local SQLite cannot
share a transaction: an uncertain outcome is never retried automatically.
Recovery keeps interrupted reserved attempts protected; interrupted
submitting attempts become uncertain even if no claim or receipt is present.
Only explicit reconciliation with the external outcome releases identities.
Historical rows and receipts are not reclassified by the additive migration.

## Verification and remaining gates

Offline tests use synthetic jobs, employer transport, concurrent SQLite
connections, and actual killed child processes at reserved, submitting and
claimed boundaries. Existing simulator confirmation/redirect/error scenarios
remain in the regression suite. No network submissions, no unattended
activation. This is not a guarantee against direct external edits to the
database/config, independent processes bypassing the application, or employer
side effects after a claim; do not edit local configuration while running.
Real Windows provisioning/browser verification (8.4), provider-specific
qualification (8.5), shadow trials and an explicit release decision remain.
