# Pass 8.6.4 — candidate bootstrap

## Observed local funnel and limits of diagnosis

The user reported 5,072 distinct identities (previously 5,118 stored rows),
4,913 exclusions for no promising fit or role hint, zero high-fit hints,
395 recently discovered identities, 34 unsupported/conflicting retrieval routes
and 34 missing descriptions preventing scoring. These are screenshot counts,
not a database export. They do not establish that all 4,913 rows are unscored,
that the two groups of 34 overlap, or what providers/roles are present.

8.6.3 required an existing high score or a positive heuristic for unscored
postings. In particular, historical rounded scores below 9 and unscored rows
with no matching words were indistinguishable in the same exclusion. Generic
search terms are intentionally removed from technical query keyword matching.
The explicit repair stage also bypassed the separately selected Dice detail
worker: its route preflight only recognized Greenhouse and Lever.

## Changes and guardrails

- The confirmed repair operation can bootstrap a never-scored row
  (both rounded and precise raw score absent), without requiring a title or
  technical keyword match. Broader fixed engineering/technology vocabulary
  improves queue ordering, not application fit. Deterministic rejections,
  known below-floor compensation, historical decisions/materials, archive,
  closed/inactive listings, application history, duplicate identity, missing
  or excessive scoring context and retries remain enforced. Historical
  low/zero/invalid scores are not automatically reset or reassessed.
- Recent publication and recent discovery with unknown publication remain
  separate. Fresh work comes first; high-fit and role/stack-hinted rows rank
  ahead of unhinted rows within a freshness category. Existing 25-per-stage
  cap, configured operation/model budgets and older-active fallback remain.
  The promising trial can observe fresh unscored cases without classifying
  them as eligible; representative cohort semantics are unchanged.
- Exact Dice GUIDs can be recovered through the existing enabled MCP detail
  interface in confirmed repair, with an exact selected-job filter (unrelated
  manual requests are not consumed). Failed unchanged Dice requests require
  an individual explicit retry. Disabled providers, rate-limit/authorization
  pauses and direct API retry cooldowns remain enforced. Exact direct ATS
  retrieval still checks ID/title; conflicting ATS IDs, unknown websites and
  untrusted URLs are never fetched as an arbitrary fallback. Summaries are
  not promoted to full descriptions. Existing application route approval
  is untouched. Description recovery rechecks protected state and posting
  digest before saving.
- Version 2 selection diagnostics include raw threshold bands, legacy rounded
  hint bands, unscored/invalid counts, current versus stale/missing precise
  provenance, active score counts, exclusion counts split by score status,
  and bootstrap runnable/selected counts. At most three examples per first
  exclusion are shown in a collapsible local table. They contain a truncated
  SHA-256 URL reference, fixed vocabulary role/stack terms, numeric score
  evidence, freshness category and description presence, not URLs, raw titles,
  companies, pay strings, descriptions or resume data. References identify
  samples without exposing the underlying URL; these examples are illustrative
  and are not a statistically representative sample. Historical v1 reports
  remain readable; no evidence tables are overwritten.
- No policy, release authority or submission changes. The approved raw
  minimum is 9.5/10; daily application ceiling 50; US remote annual salary
  floor $110,000; remote contract and 1099 $60/hour; no undisclosed pay;
  prioritize verified publication under 24h. Geographic travel/relocation
  rules and pending white/yellow thresholds remain unchanged.

## Validation

Offline fixtures exercise no-hint bootstrap, zero-score protection, raw
threshold boundaries, redacted bounded samples, exact selected Dice recovery,
provider cooldown and manual retry, conflicting routes, and a synthetic 5,072
identity / 395 recently discovered / 34 incomplete listing inventory. The
synthetic score distribution is deliberately chosen to test mixed historical
and unscored evidence, not inferred from the user's screenshot. Actual
candidate yield is unknown until a new repair and promising trial are run
on the local inventory. No live retrieval, model calls or submissions are
part of the tests.
