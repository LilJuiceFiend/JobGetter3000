# Pass 8.6.3 — Candidate starvation and pipeline diagnostics

Base: merged PR #40, main `7fa1f322ccfd1692b37005291a01b37a4a98b1f8`.
Both prior offline and Windows migration regression workflows passed.

## Observed problem, not an invented inventory diagnosis

The candidate reported 5,118 stored rows, 5,072 distinct identities, zero
enrichment attempts, zero scoring attempts and zero selected promising
shadow cases. This environment does not have the candidate's local database.
These are reported observations, not a verified explanation of the actual
distribution of that inventory.

Code inspection identified multiple reproducible starvation mechanisms:

- A promising trial required a known publication within seven days and
  a high assessment; freshly discovered records without publication
  metadata and relevant unscored records could not enter.
- Scoring required **all other application hard gates** to be clear before
  it could reassess stale provenance, even when salary, location, travel
  or legal evidence was unresolved. This was circular.
- Configured generic search titles can normalize to zero technical terms;
  relevant unscored jobs then had no way to become repair candidates.
- The stage cap was applied before checking scoring backoff, and before
  checking whether an incomplete description had a supported, enabled,
  unpaused employer route. The first N impossible candidates could
  consume the selection window indefinitely.
- Empty work returned a misleading success-like "complete" state.

## Operation

After merging and updating the Windows installation, stop continuous
search at a safe boundary and open **Shadow trials**.

1. Run **Repair evidence and reassess**, e.g. 10 per stage. This remains
   an explicit bounded operation, not a submission. The last repair
   report is retained in the normal operation ledger and dashboard.
2. Select **Promising investigation (recent first, held cases included)**
   and **Run local shadow trial**. The representative cohort is unchanged.
3. Inspect the funnel, not just the number selected. If all records are
   held, the first-exclusion counts identify where work stopped. An empty
   run does not pass qualification; "No work" is an explicit outcome.
4. Individual reviews of eligible cases and the representative cohort
   still determine qualification evidence. A promising case, repaired
   score or bulk hold confirmation is not approval to apply.

### Selection and freshness

Investigation is separate from application screening. The fit-provenance
validator is shared with the existing application gate; its validation
rules and policy thresholds are unchanged. Scoring currently missing or
stale provenance can proceed with missing/ambiguous compensation,
location or legal evidence, as long as the record otherwise meets the
investigation rules. The resulting assessment **still fails** the
unchanged application gates if any such evidence remains unresolved.
Known compensation below the approved floor, deterministic rejections,
valid current assessments, missing or overlong scoring context, existing
review decisions and prepared materials continue to exclude repair work.

The heuristic for investigation is raw fit of at least 9.0 (or legacy
rounded 9+ only when raw fit is absent), or an unscored posting matching
configured technical terms or a generic software/development role title.
These are selection hints, not application fit thresholds. The actual
autonomy gate still requires current raw fit of at least 9.5, without
unresolved qualification gaps, and all remaining gates.

Prefer genuine publication under 24 hours when configured, then known
publication within seven days, then discovery within seven days if the
publication is unknown. A future or invalid publication is treated as
unknown, not a new posting. No first-seen date is copied into publication
and discovery freshness never earns an under-24h publication claim.

Older or undated active relevant records can be considered as a bounded
repair fallback only when there is no recent runnable work in that stage.
The promising cohort also supports an older/undated **high-fit** fallback
when no recent candidates are selectable. The dashboard explicitly labels
this fallback and the freshness category per case; no older posting is
represented as newly published. Neither falling into the recent category
nor being locally active proves a vacancy is still accepting applications.
Archived, closed, rejected, applied, duplicate-suppressed, manually linked
aliases, protected application identities and dismissed/active deferrals
remain excluded; no automatic reopening.

Repair uses existing identity grouping, restrictions, retries and stage
caps; one exact identity per batch. Unsupported, conflicting, disabled,
paused or backoff-deferred direct routes and scoring retry holds are
filtered before the cap. Existing GET-only direct employer retrieval is
unchanged; no bypass, arbitrary browser scraping, or new provider access.
A protected or already-scored incomplete record still requires manual
description handling. Pay extraction remains conservative. The repair
only registers enrichment/scoring operations; no discovery, application
form fill, submission or new materials operation.

## Diagnostics and persistence

The repair funnel uses stored listing rows; the promising trial funnel uses
distinct identity representatives after the existing connected-identity
grouping. The stored listing count and distinct identity count are shown
separately. The inventory signals (high-fit hints, locally active,
recently discovered, missing description, unknown publication and
publication/discovery buckets) may overlap. First-exclusion categories
are mutually exclusive, with stage-cap/identity/fallback exclusions
included, so the following invariant is exact:

    input = selected + sum(first exclusion counts)

The repair and promising selection reports are snapshots from their own
run, not current or fabricated historical diagnostics. Reasons cover
protected/archived/closed/filtered records, duplicates, review decisions,
materials, known below-floor pay, missing/overlong scoring context,
current assessment, no actionable pay repair, source restrictions,
retry backoff, insufficient relevance, age/fallback and configured caps.
The actual invocation result additionally reports disabled stages,
missing resume, unavailable candidates at execution, interruption, stage
errors, consumed work units and model-request counts when provided by
the scorer. An empty successful stage has state `no_work`, not
`complete`; a stage error is not zero work or success.

The existing shadow-run table gains a nullable selection JSON column;
old runs remain readable without retroactively invented selection
diagnostics. New cases record the investigation freshness classification
alongside the original publication-priority evidence. The latest repair
result is stored in the existing operation-run report, identified by
operation kind. Selection diagnostics contain aggregate counts; no resume,
raw description, answer, credential, or external form data is added.
Old feedback, assessment history, ordinary review decisions, and application
identity/attempt records remain intact.

## Verification and limitations

Synthetic regressions reproduce the reported scale (5,118 listing rows,
5,072 identity groups) and the starvation mechanisms. The fixture
deliberately contains 5,070 archived distinct identities and two
recently discovered promising held identities; it is **not** a prediction
of the real local inventory. The fixture selects both held cases and
zero eligible ones, reconciling every identity. Additional tests cover
generic search terms, lower-bound pay preservation, stale assessment
with unresolved gates, retry/route/disabled/paused filters, fallback,
real operation settlement with mocked scoring, and persistent no-work
reports. No actual employer endpoints or model services were contacted.

Policy unchanged: 9.5/10 raw fit for autonomy, absolute 50 applications/day,
$110,000 remote annual, $60/hour remote contract/1099, no undisclosed
compensation, published under 24 hours priority, US remote and approved
geography/travel rules. White/yellow $65/$72 rates remain proposals.
Unattended submission is disabled. Neither a promising cohort nor a
repair report changes the release decision. Actual local funnel results
must be obtained from the candidate before live qualification.
