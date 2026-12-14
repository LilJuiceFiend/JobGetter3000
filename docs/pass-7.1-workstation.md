# Pass 7.1: Observable, actionable job workstation

Initial Windows feedback: scoring shows a 200-attempt allowance with no per-job progress, Gemini probe works but subsequent requests receive HTTP 503, existing jobs show materials needed, controls are locked while scoring, and generic document filenames are difficult to use.

## Changes in PR 17
- Forward selected scoring/provider logs, actual batch titles, committed counts and elapsed time. Model-specific HTTP 5xx cooldown; local fallback. Bounded live log, not a full durable event history.
- Refresh the dashboard at committed stage/batch/item boundaries. Read-only detail and download access during processing. Local review actions use short separate SQLite connections while the daily process lock is held; unrelated operations remain exclusive.
- Explicit job approval tied to exact posting hash; daily materials stage requires approval. Approved jobs with adequate descriptions automatically request an additional materials-only run when idle or after current daily work. Manual Prepare approved jobs remains available, subject to source approval and daily budgets.
- Incomplete listings: review, provisionally approve, reject, or paste full posting text. Approval of the new text must be explicit; a provisional approval does not silently carry forward to changed data. Manual approval may bypass the fit threshold, never hard exclusion/duplicate/history gates.
- Exact document approval tied to posting hash and bundle ID for newly approved jobs. Ready to apply is a manual handoff; no automatic submission. Existing prepared bundles retain legacy route states and access rather than being destroyed or silently marked human-reviewed.
- Readable title/bundle-based filenames and exact verified download/copy. Existing immutable storage preserved. No employer field invented.
- Cooperative stop between requests/batches, enrichment attempts and document assemblies. In-flight calls, quota sleeps, and discovery operations cannot necessarily be interrupted immediately. Completed batches remain in SQLite; new runs continue within remaining daily allowances.
- Recheck job eligibility/approval before publishing a newly rendered bundle. Unregistered files may remain for audit if a job changed mid-render.
- New document-approval table created idempotently; no existing tables or records removed.

## Remaining work and limits
- Real Windows test and CI confirmation required. Direct clone was unavailable in the assistant environment.
- No simultaneous model workers; daily pipeline remains serial, but human review can overlap it. Discovery is still stopped at stage boundary. Pause is implemented as safe stop and rerun, not suspended live requests. Live logs are bounded and in memory; reports and decisions persist.
- Jobs approved after their stage are picked up by the follow-up preparation run, subject to budgets. Failed or budget-limited preparation can be retried manually. Missing source approvals must be handled in Settings.
- UI uses a status filter and incomplete-listing table, not eight independent columns. No standalone employer folder export or drag-and-drop, no guaranteed filename company if source lacks company name.
- Creative factual tailoring and revision feedback remain Pass 7.3/7.4; current materials are conservative original/reordered résumé and template-based cover letter. Simplify remains external.
- No real application submitted in this development pass.

## Acceptance
Windows shortcut launches browser; synthetic failures and authorized live scoring show progress; approve/reject while scoring continues; stop and restart safely; verify no duplicate jobs or accidental submissions; download correct materials directly from job; check stale posting and bundle approvals.
