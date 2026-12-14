# Pass 7.4: grounded application writing and faster manual handoff

Built on Pass 7.3 career knowledge. New daily material preparation attempts creative drafts only for explicitly approved jobs. Existing documents are retained until a valid replacement is published; choose Regenerate tailored documents to request a new version with optional guidance. Material budgets still apply.

## Writing
- Local Ollama only, including a separate critical factual-audit prompt. No career evidence, original resume, or document drafts sent to Gemini.
- Model rewrites only clearly delimited original resume bullets in their existing role, with original bullet as evidence. It can append a small, separately labeled additional qualifications section using approved career facts and original evidence. Unchanged lines, including employment headers, dates, contact details and education, are retained.
- Cover letter is composed for the posting, with evidence IDs for candidate claims. No fabricated qualifications or invented personal enthusiasm.
- Deterministic plan validation checks allowed IDs, numeric claims, shape and length. A second model call reviews scope, meaning, technologies, credentials, ownership and direct/transferable/learning distinctions. It uses the same configured local model with a different prompt; it is not independent external verification.
- If the resume PDF/text pair or rendering cannot be verified, preserve the original PDF and retain an audited tailored cover when possible. If writing or audit fails, keep an existing valid bundle or use the previous deterministic original/reordered material path. No new documents replace a previous valid bundle on failed explicit regeneration.
- Bundle hashes cover exact documents and provenance. Referenced supplemental fact revisions must still be current and approved to use the bundle. Revoked facts invalidate affected drafts, but history and files remain.
- Human document review remains required. The job detail screen shows original evidence alongside generated statements. Creative bundles cannot enter the automated application path. No new automated application submission.

## Handoff and unavailable vacancies
- Open application folder replaces browser downloads in the job card and details. On Windows the local server opens the verified bundle directory using the OS; other platforms return the path. The caller cannot supply a filesystem path. Copy cover letter still works.
- Posting closed is a reversible availability state, not rejection or match feedback. It preserves fit score, documents, application history and user preferences, excludes further scoring/preparation, and blocks automated reservations. Find closed positions under Show saved decisions / closed postings; rate their desirability or reopen explicitly if the vacancy returns. This is user-confirmed closure, not automatic vacancy checking.
- Existing bundle folders retain their stable hash naming; no file duplication into Downloads.

## Limits
Actual writing quality, Ollama speed, PDF rendering of the candidate's real resume, and Explorer launch on the candidate's workstation require acceptance testing. Factual audit is a model heuristic, not a guarantee. A local call can take up to the configured 180-second HTTP read timeout; stopping waits for an in-flight call. A creative resume may be unavailable if there are no safe bullet boundaries, no applicable evidence, or a source/PDF mismatch. No free-form document editor in this pass: use revision guidance and review the resulting draft. No external submission or live model calls during development.

Tests cover plan constraints, audit rejection, fact retirement, closure/reopening, saved positive feedback, folder authentication and exact bundle resolution; the existing browser handoff regression now opens the folder rather than downloading a copy.
