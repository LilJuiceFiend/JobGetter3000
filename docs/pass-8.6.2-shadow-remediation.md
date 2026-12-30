# Pass 8.6.2 — Shadow trial remediation

Base: merged PR #39, main `242dcbb483bcb88435d944e6fef6e4b989d3f39b`.
Both the prior offline and Windows migration workflows succeeded.

## Why this pass exists

The candidate reported a representative run of 100 stored listings, zero
screen-eligible cases, 84 compensation holds, 73 provenance holds, 44 remote
eligibility holds, 32 description holds and 100 unreviewed cases. These
overlapping counts describe a historical local cohort, not an audited error
rate or a count of live, suitable vacancies. This development environment
does not have the candidate's actual database. Do not fabricate improvements
to those counts or lower policy gates to make a trial pass.

## Candidate workflow

1. Update the Windows installation after this PR is reviewed and merged.
   Open **Shadow trials**. Stop continuous search at its safe boundary.
2. Select **Repair evidence and reassess**; choose 1–25 per stage (default
   10). This explicitly allows the existing configured enrichment/scoring
   operations, not application or form access. The result reports actual
   enrichment attempts, recovered pay, and completed assessments. Configured
   zero stage limits, source pauses and model retry/usage limits still apply.
3. Select **Fresh promising (published within 7 days, high fit)** and
   **Run local shadow trial**. Publication must be recorded and recent;
   discovery date is not a substitute for publication. There is no padding
   to 100. Raw fit must meet the configured autonomy threshold, or legacy
   rounded fit must be at least 9 when no raw value exists. A legacy 9/10 is
   only a sampling hint, never an eligible score. The actual gate is 9.5/10
   with current provenance, no gaps, and all the remaining hard gates.
4. Use **View** to switch between the latest representative and promising
   cohorts. The original representative sampler is unchanged and its
   historical rows and verdicts remain in the database. The promising
   cohort is intentionally biased toward plausible current matches;
   it is not a representative qualification sample. Earlier runs remain
   queryable by run ID through the report function.
5. On either cohort, use a deterministic hold filter to review a group.
   Select only cases for which the displayed hold is sufficient, or select
   all after reading the group. **Confirm selected holds** requires explicit
   confirmation and checks all selected case/digest pairs, run binding,
   current posting/assessment and the current deterministic reason. On
   any conflict the entire batch rolls back. An individual verdict can
   subsequently replace a bulk verdict, append-only. A bulk agreement
   does not establish that other reasons were independently reviewed,
   does not change regular job decisions and is excluded from qualification
   counts. Eligible and ambiguous cases require individual review.
6. Re-run the representative cohort when useful; do not sum repeated or
   overlapping cohorts to reach the 100-case target. A case altered by
   repair must be rerun rather than reviewed against stale evidence.

## Bounded remediation and compensation evidence

- The repair button uses the normal process lock, work reservations,
  retry backoff, configured model router and candidate source approvals.
  It registers only enrichment and scoring stages, never discovery,
  materials, application inspection, reservation or submission.
- Prioritize genuine publication under 24 hours, then recent active
  promising records. Repair considers the preceding seven days and can
  use recent discovery only when publication is unknown; this is not
  counted as publication freshness. Select high old/raw fit or relevant
  unscored jobs matching configured technical search terms. Exclude
  protected, archived, rejected, automatically suppressed or manually
  linked duplicates and jobs with review decisions or prepared materials.
- Missing unscored descriptions may be retrieved from existing supported
  direct employer public APIs (Greenhouse/Lever); existing disabled
  providers, pauses, route identity validation and retry guards apply.
  No arbitrary browser scraping or implicit Dice access. The normal
  separately approved/queued Dice detail flow remains unchanged.
  Incomplete already-scored postings, unsupported routes and protected
  records are still manual. No promise that all 32 missing descriptions
  can be repaired.
- Compensation recovery only accepts an explicitly labelled USD base
  salary/rate in complete stored source text, with a stated unit (or
  unambiguous annual/hourly label), no conflicting amounts and successful
  validation by the existing compensation parser. The original structured
  pay is retained if contradictory. The existing lower-bound floors,
  employment-type checks and ambiguity safeguards still apply. Local
  pay-field edits are audited with before/after posting hashes and pay
  text; old fit/provenance remains until changed inputs receive an actual
  replacement assessment. Score history retains the previous precise
  provenance's posting digest. The same extraction is used in public ATS
  normalization/live verification, and supported explicit Lever hourly
  fields are retained. This is limited extraction, not an LLM guess, and
  does not guarantee that every disclosed salary will be understood.
- Cases separately report supported structured pay, an extractable
  labelled rate, missing description, present/ambiguous pay evidence,
  or no explicit pay evidence found. Historical v1 evidence is labelled
  not recorded, not retroactively classified. These are heuristic
  evidence categories, not proof that an employer has never disclosed pay.
- The scoring stage targets only stale/missing provenance where the other
  recorded hard gates already permit a possible match. It uses the
  existing batch scorer, retries, approved sources and rolling cloud
  request limit; the score is never invented. An old lower fit with
  valid provenance is not automatically rescored. Failures and unavailable
  evidence remain holds. No historical mass rescoring occurs.

## Nationwide US remote

Recognize explicit wording such as United States (Remote), Remote (U.S.),
Remote within the US, Remote anywhere in the United States, US-only
remote phrasing, and fully remote USA. A bare remote label, city-specific
remote label without unambiguous national scope, mixed/non-US scope,
state restrictions, hybrid/on-site, relocation and travel ambiguity remain
reviewable. All US locations remain eligible for remote work; explicit
restriction language is checked conservatively. The existing geographic
map, transit rules and pending onsite rate decisions remain unchanged.

## Validation and policy

Metrics distinguish independent representative reviews, bulk confirmed
holds, promising cohort reviews, inspected plans, and eligibility review
denominators. Zero reviewed eligible decisions means **Not measured**,
not a 0% failure rate. Bulk agreement is never independent qualification.
Neither cohort grants approval or enables unattended submission.

No thresholds or approved policy values changed: 9.5/10 raw,
50 applications maximum daily, $110,000 remote annual, $60/hour
remote contract/1099, no undisclosed compensation, priority for
publication under 24 hours. White/yellow hourly proposals ($65/$72)
remain unapproved, map and travel rules unchanged. No applications made.

Verification: synthetic offline tests cover explicit geography and holds,
salary extraction and conflicting evidence, exact public GET retrieval
using mocked transport, working budget-scoped repair and scoring, rechecked
live salary consistency, protected/duplicate selection, previous evidence
and score provenance retention, separate cohort reporting, atomic
bulk verdicts, and endpoint confirmation and no-submission fences.
Browser-dependent tests require the pinned CI environment.
