# Pass 9.1 — Make the Search Work

## Evidence and diagnosis

The supplied redacted diagnostic bundle recorded one discovery run with 20 source attempts,
29 new listings and three errors; 14 later discovery runs attempted no sources.
There were 24 completed scores and 66 verification work units, no enrichment or materials,
and no primary review matches (37 manual-only enrichment candidates). The inventory
contained 5,147 listings; only 145 had current validated assessments, and the largest
precise raw score was 805 basis points. The bundle did not include source-level
schedule state, so it cannot establish the cooldown for each provider individually.

Code inspection confirmed that every successful board, including bounded rotating search
queries, was delayed for a full day. The five-minute setting was the polling interval,
not a guarantee of a provider request. Mixed source errors also imposed a blanket
15-minute stage backoff, in addition to durable provider-specific backoff.
Review used the existing combined rounded score, including salary and geographic
deductions, even when current component evidence could support professional review.

## Changes

* Successful searchable boards (enabled Dice, consented JobSpy, authorized keyed APIs)
  revisit after 30 minutes; ordinary whole feeds and employer feeds retain the old
  cadence. Upgraded successful cooldown rows are shortened only when their last
  attempt succeeded; failures, claims, provider pauses and Retry-After remain intact.
  Five minutes is still the scheduler polling interval. Per-source request limits,
  stage reservation limits and access permission are unchanged.
* A partially successful discovery run no longer imposes a blanket stage backoff;
  per-source failures remain durable. Genuine orchestration failures still back off.
* Prioritize configured explicit technical queries before generic ones while retaining
  all configured query strings and feedback-based rotation. Recognize C#/C Sharp
  and .NET/dotnet aliases in local ranking; never reject based on missing hints.
* For newly discovered (within 24 hours), unscored exact Dice URLs with configured
  technical evidence, the enabled official Dice route may recover up to three full
  descriptions per enrichment batch, within existing attempts, after selected
  requests. No historical sweep, arbitrary scraping, or retry of failed requests.
* Version `professional-review-v1` permits manual review using current, validated
  professional component fit at the configured review threshold; legacy combined
  review semantics remain. Existing hard deterministic rejection, duplicate and
  ledger protections remain. The primary queue and Yes/Later checks use the same
  review predicate. Yes is intent to prepare, not consent to submit; existing
  guarded eligibility, exact raw 950 basis-point minimum and all approved autonomy
  gates are unchanged. Manual preparation and handoff remain separate from guarded
  application screening. No historical assessment is rewritten.
* Existing redacted rotating logs now explain zero-work cycles with counts of
  enabled, due, paused and cooling sources at schedule start, next due delay, and
  bounded reason codes. No job/source tokens, URLs or raw errors are exported.
  Historical logs cannot be retroactively reconstructed.

## Validation

Offline synthetic tests cover legacy cooldown migration, rate-limit/blocked
protection, idle run reason and redaction, technical alias/rotation, recent Dice
description recovery, mixed provider failures and professional-review selection
without authority. Real quality/volume must be assessed from a fresh local
continuous session and a new diagnostic bundle; no real employer traffic is
required by the tests. Automatic submission remains disabled.
