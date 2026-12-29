# Pass 8.6 — shadow trials

Base: merged PR #37, main `b482b811bc12ca8851af7a35bfdd4a9ffb9e9290`.
The prior offline and Windows Actions workflows passed. This pass provides
the machinery for candidate-reviewed trials; it does not certify live
application availability, grant authority, or report fictional results.

## Run locally

After reviewing and merging this PR, update the existing Windows installation
using the normal JobGetter installer, then open **Shadow trials** in the
local GUI. Stop continuous search before running a trial.

1. Choose up to 100 cases and **Run local shadow trial**. It samples only the
   existing local jobs database, with no new fetches, model calls, document
   generation, form access, or submission. It is valid to run on an empty
   database; the report will show zero cases.
2. Inspect the latest trial. For each case, review the actual stored posting,
   fit provenance, compensation, location, requirements and whether a hold
   was warranted. Save an independent shadow verdict: agree, hard-gate
   violation, missed eligible match, plan/evidence problem, or unresolved.
   Feedback is append-only, bound to the exact evidence digest, and separate
   from ordinary match feedback, preferences, or job/document approval.
3. Optionally, if actual automated read-only access is permitted for the
   exact employer routes already approved locally, explicitly confirm the
   permission checkbox and choose **Run trial with permitted GET-only form
   inspection**. The route must be supported, the posting must pass all
   deterministic autonomy gates, the exact route permission and approved
   answers must exist, and source-verified noncreative materials must be
   present. The posting API and form are checked through fixed provider
   routes only. JavaScript, cross-origin requests, redirects and all POSTs
   are blocked. Nothing is filled or uploaded. The same native planner
   evaluates approved answers against the inspected form; the shadow report
   retains counts and blocker categories, never the actual answers.
   A missing, inaccessible, changed, ambiguous or unsupported form is a
   hold. An unavailable/restricted provider defers any further inspection
   of that provider during the trial; changed route/answer approvals block
   further inspection. Do not use the checkbox to bypass provider restrictions.
4. A new trial makes a new cohort. Historic cohorts and verdict revisions
   stay in the local shadow tables; the GUI shows the most recent cohort.
   Do not sum repeated runs to claim 100 unique cases. A partial inventory,
   interrupted run, or unresolved review has a smaller denominator.

## Evidence and measures

The sampler groups exact shared job identities and manually linked duplicates
transitively; one representative from each group can count per cohort.
Round-robin provider and coarse fit/protected strata, with recorded publication
under 24h favored within each stratum, reduce single-provider/high-score
sampling bias. This is purposive, not statistically random. Held and
unsupported destinations are deliberately included. A protected identity
is independently checked even if advisory eligibility regresses.

Separate counts are maintained for all stored listings, distinct identities,
selected cases, recorded cases, reviewed cases, eligibility passes, complete
inspected form plans versus local-only plans, source coverage, freshness,
identity holds and identity false eligibility, reasons for withholding,
unresolved reviews, reviewed hard-gate violations, missed matches, and plan
problems. The hard-gate violation rate uses explicitly reviewed eligible
gate decisions as its denominator and is undefined without such review.
The 100-case target refers to independently reviewed real-inventory cases
in one cohort, including holds; the number of fully inspected application
plans is separately recorded. Synthetic runs explicitly contribute zero
toward the target. The software cannot establish that every stored posting
is real, that a candidate verdict is correct, or that the sample is
representative of future vacancies.

The local database gains only additive shadow run, case and feedback
tables. Local job URL references allow candidate review; evidence consists
of fixed status/reason codes, score, provider, freshness, identity flag,
version, content/approval hashes, and aggregate field/blocker counts.
No answer values, arbitrary field labels, resume bytes/text, full posting
HTML, screenshots, session credentials, or submission payloads are copied
into the shadow evidence. No evidence is uploaded to GitHub or a model
provider. Standard dashboard refresh retains its existing lifecycle
behavior; the shadow planner itself does not update scores, postings,
review decisions, materials, quota, submission authority or ledger.
The run commits individual cases, supports cancellation between cases,
and records interruption on caught exceptions. An OS-killed process may
leave a running/incomplete cohort; earlier committed evidence is retained
and is not claimed as a completed run.

### Known coverage limits

- Greenhouse's current public-feed normalizer returns no explicit structured
  salary. A stored salary that cannot be verified against the fresh feed
  creates a posting mismatch, not a fabricated compensation match. This
  can limit Greenhouse inspected-plan coverage.
- Browser inspection is deliberately exact GET/HEAD to the form URL only;
  third-party scripts, redirects, authentication, embedded forms, dynamic
  UI, or unsupported questions remain manual. Lever US/EU use the existing
  validated posting endpoints and no direct submission API.
- Local plans are not proof of a live form or of current availability.
  A complete inspected plan is still not permission to submit. A review
  is historical; a changed posting/assessment requires rerun rather than
  new agreement with stale evidence. Exact field values are not displayed
  or persisted by shadow mode; use the existing private form-review flow
  when appropriate and permitted, without consenting to submission.

## Verification

Local regression: 370 passed, 80 skipped; two dependency deprecation
warnings. The skipped browser tests require the pinned Chromium environment
(including four new exact GET-only shadow browser variants); GitHub Actions
will exercise those in the existing isolated Windows and Linux suites.
No actual vacancy or employer site was accessed in these engineering tests;
real candidate qualification progress remains unmeasured.

## Policy and exit gate

No autonomy settings have changed. Raw threshold 9.5/10, absolute daily cap
50 (reviewed cap may be stricter), remote salary minimum $110,000, remote
contract/1099 minimum $60/hour, disclosed compensation only, priority for
postings under 24 hours, US remote eligibility, reasonably compensated
business travel up to twice annually, and the approved map/corrections
remain intact. White/yellow proposed $65/$72 hourly floors remain pending.
No unattended or real submission is enabled.

Pass 8.7 is a separate candidate release decision. Before even a supervised
pilot, review the actual sample size and provider distribution, resolve
unknowns and all hard-gate/identity false positives, verify the live forms
and permission basis in scope, and review pending geography/pay decisions.
Zero observed violations with no independently reviewed eligible cases is
not evidence of safety. No automatic go-live follows the target metric.
