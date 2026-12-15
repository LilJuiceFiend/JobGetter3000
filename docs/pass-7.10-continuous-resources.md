# Pass 7.10: continuous processing and resource management

Discovery, direct enrichment, scoring and explicitly approved document preparation no longer stop because a local-calendar-day work counter reaches a maximum. Existing positive work settings cap one-shot runs (one discovery cycle per run), and continuous mode uses smaller bounded batches; zero disables a stage. The database still records usage and conservative reservations, and the dashboard changes its reporting date at local midnight without resetting cooldowns. Existing settings and history are preserved.

The discovery interval is configurable from 1–60 minutes, default 5; the existing source scheduler and provider-specific request caps/cooldowns still apply. Failed stages retain their existing backoff. Reviewed application authorization retains its separate strict daily ceiling and explicit approval requirements.

Cloud model requests have a configurable shared rolling 24-hour reservation cap (0 disables cloud; default 1000), in addition to the existing per-model, per-minute and token limits. These are conservative application limits, not verified provider entitlements. Quota exhaustion falls back to the configured local model where possible. Local inference has no daily ceiling, but remains sequential and bounded; local reads allow up to 180 seconds of inactivity.

Scoring failures receive durable per-posting retry backoff starting at 15 minutes, doubling to at most 24 hours. Changed postings start afresh; an explicit reassessment request can clear the current cooldown once. Prior valid scores survive failure. Scoring diagnostics distinguish successful results, failed/stale results, unclassified failed stages, interrupted and in-flight reservations, retry-deferred postings, and recorded cloud/local HTTP requests. Older stages cannot supply missing route-level counts. Interrupted reservations are not proof of actual model work.

No new automated submissions or source access permissions. No real-workstation throughput benchmark; synthetic tests cover accounting, retry cooldown and rolling cloud cap.


## Dice detail follow-through

Previously a successful Dice detail request was deleted immediately, so the posting vanished from Needs Information while awaiting scoring (or stayed absent if the score was below the review threshold). Now the request retains its retrieved posting hash, queues priority scoring, and appears in Selected Dice detail requests with a current status. Queue reasons include provider cooldown, disabled stages, scoring retry cooldown, failure, and changed posting. Older saved descriptions awaiting scoring are shown where space permits without reconstructing lost selection history. No new detail calls are made without an individual selection. No live Dice response or workstation database was accessed; this fixes observable workflow gaps, not a confirmed diagnosis of any specific failed remote request.
