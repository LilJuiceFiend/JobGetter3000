# Pass 6.3.1: Local preference calibration

Stacked on Pass 6.3 PR #10, whose fresh regression and form probe succeeded.
Live form probe 49125951346: one Greenhouse and one Lever form inspected,
both flagged challenges and other unsupported controls; remaining two
postings skipped after provider pause. Zero POSTs. Manual handoff remains
essential; no restriction bypass or automated permission inference.

Feedback: four explicit ratings plus optional local literal note. Editing or
clearing replaces/removes the current rating. Bound to exact posting hash;
changed postings invalidate old ratings as training evidence. Existing
fit score, hard constraints, application history, approval and material
integrity gates are unchanged. Queue ranking uses fit score plus explicit
rating (-2..+2), or a conservative learned adjustment (-1.5..+1.5) from
title terms with at least two examples and exact source with at least three.
Ties preserve prior queue order. This is a transparent heuristic, not a
trained model. No LLM call or transmission of feedback. Notes are not
automatically parsed into rules. Source preference summaries are present
in the local review report; discovery scheduling is not changed yet.
The initial goal is to learn from real feedback before touching source
schedules or scoring prompts. No job is automatically dismissed or applied
because of a rating. Low-fit and filtered jobs remain excluded under the
existing queue rules; user can adjust the separate fit threshold.

New tests cover rating persistence, reversible feedback, stale posting
binding, conservative similar-title inference and unchanged stored fit.
Fresh CI pending. Actual user feedback and its effect on daily yield remain
untested. No installation changes or real application submissions.
