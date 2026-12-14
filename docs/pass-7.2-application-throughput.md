# Pass 7.2: application throughput and assessment reliability

## User feedback
An existing fit assessment ended mid-sentence, without the model prefix, score components, gaps, or flags of current weighted scoring. Its format is consistent with a legacy assessment, but its origin cannot be established without inspecting the local record. A manually noticed duplicate also needs a distinct action from rejection.

## Changes
- Weighted scoring asks for short complete sentences and rejects output that does not end in sentence punctuation; explicit provider truncation remains invalid. Increase weighted output allowance from 3072 to 4096 tokens. This heuristic does not guarantee semantic completeness.
- Render current assessments with matching skills, assessment, component scores, gaps, review flags and model; label earlier legacy-format records as potentially incomplete.
- Reassess fit queues the exact current posting. Score pending jobs processes requested assessments ahead of ordinary unscored work without running discovery or preparation. The existing score is preserved until a valid replacement is committed and archived. Existing user approval and historical materials are retained; changed postings cannot inherit a stale assessment.
- Mark as duplicate opens a searchable picker. Choose the exact original, confirm both records' hashes, and preserve both records. Duplicate link survives triage, excludes redundant work, expands the application identity group, and can be restored from saved decisions. No negative preference feedback or automatic fuzzy merging. A posting with application history must be kept as the original. The user must inspect both postings; similar titles alone are not evidence of duplication.
- Direct resume download and cover-letter copy on Ready to apply cards. No external submission automation added.
- Catch ordinary keyboard interruption at server shutdown; in-flight requests may still delay closure.
- Tests exercise stale duplicate selection, persistent triage, duplicate application protection, retained assessment history, and truncated assessment rejection.

## Limits and acceptance
- CI and real Windows testing remain required. No live applications or model requests were made in development.
- The duplicate picker links records rather than combining descriptions or copying document bundles; choose the better or already-applied record as original. Existing reservations keep their identity history after restoration.
- Reassessment uses existing daily scoring budgets. It is queued immediately but a scoring-only or daily run must process it. A failed model request keeps the existing score and the request.
- Current resume and cover-letter generation remains conservative. Verified career facts, human-quality writing, revisions, and independent factual verification remain upcoming work, not implemented here.
- No new paid services or changes to salary/remote preferences.
