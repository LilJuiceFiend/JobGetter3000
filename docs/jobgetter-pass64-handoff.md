# Pass 6.4: Integrated workflow and GUI acceptance

Base: main cd4ae4e83fb42338d26919329e73991c4b0fde83, merged PRs #10 and #11.
Regression runs 49125950828, 49127056015 completed successfully on their
respective heads. Form probe 49125951346 inspected two real employer
forms; both were blocked by challenges and other controls. Two other
sample URLs were skipped after provider pauses; zero POSTs. No employer
automation coverage claim is warranted.

## Integration fixes

- Daily material preparation respects the same preference-adjusted order
  as the review queue, but preserves the fit threshold, ledger and dismissal
  gates. CLI bulk material assembly retains prior fit ordering.
- Public posting refresh does not require application route approval.
  It remains an exact, unambiguous known ATS GET, checks policy and history,
  preserves old assessment and invalidates stale score/materials. Actual
  application inspection and submission retain the explicit route gate.
- Incomplete source descriptions are clearly labeled excerpts and can be
  inspected locally from the incomplete listings table, never marked scored
  or fully verified merely by opening them.
- Clipboard copy requests current verified bytes, not potentially stale
  cached text. Downloads still require private session, exact job/bundle,
  allowed file name and content verification.
- The queue exposes shown, rated and incomplete counts.

## Acceptance evidence

Added a real Chromium + loopback HTTP + actual Controller + disposable
SQLite integration test: approved synthetic original PDF, prepare materials,
rank two jobs, rate and reorder, download exact PDF bytes, view a source
excerpt, explicitly record a synthetic manual application, check history,
rebuild fresh controller and verify ledger, rating, and unchanged fit.
The browser aborts every non-loopback request. No actual employer,
credentials, candidate data or submission. Existing synthetic tests also
exercise native form confirmation, concurrency, budgets and security gates.
Fresh results pending at authoring. No claim of actual Windows GUI use,
visual review of candidate PDFs or model accuracy.

## Pass 6.5 handoff

1. Verify final PR CI and merge state, inspect installer/launcher and current
   legacy data directory. Do not assume a path or model name without evidence.
2. Provide isolated checkout/runtime, immutable backup and SQLite backup
   (including WAL-safe preservation), migration verification and rollback.
   Preserve history, approved artifacts, feedback and original sources;
   legacy tailored files are not approved materials.
3. Check exact model availability/config and benchmark same scored sample
   locally, compare to user ratings and confirm quota behavior. Do not
   transmit full resume or actual secrets to GitHub.
4. Run a real search from isolated Windows runtime; record incremental yield,
   time to review and manual application time. Keep automation disabled
   except individually approved compatible forms.
5. Validate actual PDF appearance, source approval, GUI start/stop and
   restart, duplicate prevention, failure/rollback and user acceptance.
   Do not replace original installation without explicit authorization.

The deployment milestone is not yet met. No real applications, local
installation modifications, or merges by the assistant.
