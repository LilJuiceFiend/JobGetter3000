# JobGetter3000 — Pass 3: Truth-preserving application materials

Pass 3 starts from merged Pass 2.1. The new opt-in JobGetter path does not ask an AI to write a resume or cover letter. It never invents skills, achievements, metrics, job titles, dates, employers, degrees or certifications. No candidate-specific facts, credentials or generated material are committed. The local installation and existing DB are unchanged by the PR.

## Why replace the upstream generator?

The legacy prompt allowed related tools the candidate might learn and the judge tolerated stretches. Model output cannot be made factually reliable merely by asking another model to review it. In JobGetter mode we instead use an explicit candidate-attested source and mechanically enforce exact wording. Legacy rewriting, PDF conversion and application acquisition are disabled in this mode. Original ApplyPilot behavior remains available outside opt-in mode; do not use that path for JobGetter.

## Source approval and claim library

The source of truth is the candidate's reviewed original resume.txt and resume.pdf. Approval is a local explicit action, not verification of employment by a third party. The command snapshots both files, optional reviewed claim library and an SHA-256 manifest under the data directory's jobgetter-private/materials/approvals. It switches the active approval pointer only after the snapshot is complete. Files are private local data; never commit them. A changed original file does not silently update an approval. Review and reapprove new versions deliberately.

The optional draft command extracts contiguous runs of clearly delimited single-line bullets and creates source line IDs, exact text and tags actually found in each claim. Unrecognized layouts and ambiguous wrapped runs are left unchanged. It does not infer facts or automatically approve a claim. A candidate can remove entire groups or tags before approval. Claims cannot be added, rewritten, reassigned across runs, or augmented with unsubstantiated tags. Review contextual dependencies between bullets; omit a run if order matters. New facts must be incorporated into the original reviewed resume and reapproved, not added by the model.

The job title and job description are untrusted inputs used only for token matching. No job-posting wording is copied into the resume or cover letter. The job's title has extra weight; ties preserve original order. Only approved contiguous runs can be reordered, never roles, dates, other sections, or certification lines. All original content stays present.

## PDF and cover letter

If the approved PDF and text do not have identical extracted content after whitespace normalization, reordering is disabled for that job and the exact original PDF is copied. A reordered resume is rendered in an offline, JavaScript-disabled Chromium context with escaped source text, blocked requests and no external resources. PDF text must match the intended text and page limits before use. Any rendering or verification failure results in exact original-PDF fallback. When no bullet ordering changes, the original PDF is used without rendering the resume. Text snapshots are decoded as UTF-8 (a BOM is ignored); the original PDF is byte-for-byte identical. A candidate should verify their original PDF and TXT contain the intended information; fallback does not certify their equivalence.

Cover letters use fixed neutral wording with at most two complete approved, relevant bullet excerpts, quoted as accomplishments from the resume. No new company claims, new metrics, or invented reasons for interest. Without relevant approved claims, a short generic cover is generated. The current tone is deliberately conservative; edit the reviewed original source for improved wording. Cover text is generated with every resume bundle; a verified one-page PDF is included if rendering succeeds. If it fails, only cover text is available. No claim is made that these documents have been visually reviewed or that they meet a particular employer's formatting requirements.

## Integrity and storage

Each job receives a content-addressed bundle containing resume.txt, resume.pdf, cover.txt, optional cover.pdf and manifest.json. The manifest binds exact job URL, posting metadata/content digest, source approval, assembly version, claim IDs/order, file hashes and original/reordered mode. Verification reconstructs expected text independently, checks every file hash and compares PDF text (or original PDF bytes). Modified posting fields, changed active approval and tampered files invalidate the current bundle. This is integrity protection against accidental or unapproved changes, not a security boundary against a malicious local user who controls both code and approval files.

The additive jobgetter_materials table stores bundle references, preserving old versions and legacy jobs.tailored_resume_path/cover_letter_path. No legacy files are deleted, copied into new bundles or treated as verified. Applied/in-progress jobs and known duplicate identities are excluded; new bundles can be created for previously prepared but unsubmitted jobs if they still meet the threshold. Candidate eligibility, opening freshness, application authority, actual employer requirements, and external submission status are Pass 4 concerns. Legacy pending-apply and pending-tailor queues are empty in JobGetter mode; ready-to-apply remains zero. Status reports material record counts separately from historical files. Use the material audit for integrity-checked counts, not the raw record count.

## Local usage (after review and isolated installation)

Install the reviewed branch in a separate checkout and environment. pypdf is now a runtime dependency; Chromium is optional for the original-PDF and cover-text path. Keep the existing data separate until deployment is authorized. Existing resume/profile/API keys must not be copied into Git.

    $env:JOBGETTER_ROUTING = '1'
    $env:APPLYPILOT_DIR = "$env:LOCALAPPDATA\JobEngine-pass3"

Put your reviewed original resume.txt and resume.pdf in that isolated data directory. The existing originals are not changed.

Fastest safe option: use exact original PDF and generic cover letter. Only execute approve after reviewing both local files.

    python -m applypilot.jobgetter_materials approve --confirm

Optional source-bound tailoring: draft the local claim library, open it and review the actual bullet groups and tags, remove groups/tags that should not be reordered, then explicitly approve.

    python -m applypilot.jobgetter_materials draft
    $claims = "$env:APPLYPILOT_DIR\jobgetter-private\materials\draft-claims.json"
    notepad $claims
    python -m applypilot.jobgetter_materials approve --claims $claims --confirm

The claim draft is never implicitly approved. The command refuses to overwrite an existing draft. All these actions are local, no LLM and no cloud calls.

Prepare the highest-fit jobs from an isolated job DB:

    python -m applypilot.jobgetter_materials prepare --min-score 8 --limit 20
    python -m applypilot.jobgetter_materials status --min-score 8

Or use applypilot run tailor --min-score 8 in JobGetter mode. Tailoring now prepares both resume and cover; cover and pdf stages audit existing bundles instead of converting the old directories. They do not submit anything. For a specific existing posting, use:

    python -m applypilot.jobgetter_materials verify --url "https://example.com/job/123"

Review actual generated PDFs and covers before relying on them. In particular, confirm the source formatting is acceptable, that role scope remains clear and that bullet excerpts make sense in context. Existing generated resumes previously found to contain unsupported claims are not approved sources.

## Validation and handoff

Offline tests use synthetic candidate data, a text-bearing PDF fixture created with pypdf and fake render functions. They exercise exact source preservation, prohibited new claims/tags, snapshot and output tampering, job/approval invalidation, original-PDF fallback, HTML escaping, and DB history isolation. CI runs all pass suites on Python 3.11/3.12. No live candidate data, LLM, external calls, browser submission or Chromium rendering is exercised by these tests. The local development checkout has been unavailable due to network restrictions; check CI rather than inferring it passed. Real PDF appearance, actual source parsing coverage, and throughput must be tested on the user's Windows machine in isolation.

Pass 4: consume only latest_valid verified bundles, reverify exact posting/source/files immediately before any use, enforce real eligibility and allowed application routes, require user confirmation for uncertainty, never bypass CAPTCHA or access controls, record outcomes and prevent duplicates including manual applications. Browser execution is still disabled. Pass 5: launcher and persistent daily scheduling/reporting. Pass 6: end-to-end controlled validation and deployment. No automated merging.
