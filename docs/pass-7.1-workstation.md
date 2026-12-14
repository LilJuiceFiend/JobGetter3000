# Pass 7.1: Observable, actionable job workstation

User feedback from the initial Windows run: scoring shows a 200-attempt allowance with no per-job progress, Gemini probe works but subsequent requests receive HTTP 503, five existing jobs show materials needed, controls are locked while scoring, and generic document filenames are difficult to use.

## 7.1a: immediate diagnostics and UI clarity (this branch)
- Forward selected scoring and provider progress messages to the local dashboard.
- Cool down individual cloud models after HTTP 5xx; retain local fallback.
- Allow read-only details and exact verified downloads while the daily worker runs.
- Make job-review labels explicit; give downloaded materials a sanitized title and bundle identifier.
- No new submission behavior; no migration or deletion of existing bundles.

## Remaining 7.1 acceptance criteria (not implemented in this branch)
- Show actual pending and finished counts, active titles, elapsed time, provider, retry/fallback, last successful progress and failures; retain bounded run logs.
- Cooperative stop/pause at request or batch boundaries, persist completed results, resume without rescoring or losing decisions; do not claim instant cancellation of in-flight remote inference.
- Refresh committed results while workers run. Preserve the existing exclusive operation lock for unsafe actions. Design short serialized SQLite transactions or durable action queue for safe review/approval/rejection and feedback while discovery/scoring continue. Test concurrent updates, stale posting hashes and restart recovery.
- Human-facing queues: Needs information, Review matches, Preparing documents, Review documents, Ready to apply, Applied, Rejected and Later. Every item explains its next action. Missing pay is a review flag, not automatic rejection. Missing descriptions require manual review and optionally supplied posting text; do not invent a score.
- Approve job before tailoring, tied to exact posting version. Rejection is distinct from negative preference feedback; allow optional rejection reason; no automatic application. Existing auto-preparation remains until this gate is implemented and tested (Pass 7.2 dependency).
- One job card provides employer link, exact current resume download, cover-letter copy/download, material status and approval. Use human-readable names with unique IDs; preserve immutable versioned originals. No guessing employer identity where unknown.
- Explicit manual application recording after the user actually submits; Simplify is external and not integrated by this pass.
- Creative factual tailoring remains in 7.3/7.4; current material generation is conservative and should be described honestly.

Acceptance: Windows shortcut launches browser; show progress through synthetic failures and live authorized runs, approve/reject while scoring continues, stop and restart safely, verify no duplicate jobs or accidental submission, and download the correct materials directly from the job without finding internal directories.
