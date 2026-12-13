# JobGetter3000 — Pass 4: Reviewed application workflow

Pass 3 CI succeeded and the owner merged PR #4. This pass implements a new, narrow application workflow in JOBGETTER_ROUTING=1 mode. It does not reuse the upstream Claude/Chrome permission-bypass launcher, send credentials to a model, or submit any applications during development. The old launcher remains available outside JobGetter mode; do not use it as a workaround.

## Scope and decisions

The first live adapter handles simple native, single-page Greenhouse and Lever (US/EU) application forms on exact approved tenant/requisition URLs. The published job GET endpoints verify title, ID, destination, current description and available location/compensation before form inspection; they are never used to POST an application. Exact ATS identities normalize recognized aliases and tracking variants. Unknown ATS systems, complex JavaScript forms, multi-step flows, login walls, CAPTCHA, access restrictions, custom controls, consent/signature/EEO fields and unrecognized destinations are manual-review cases. This is deliberately not a universal site automation agent.

The browser starts a fresh nonpersistent Chromium context, disables scripts and service workers, blocks requests outside the approved host, and permits no writes while inspecting or filling. It uses static DOM inspection, exact labels, native form validation and verified file buffers. Only an ordinary same-posting multipart POST with a recognized native submit control is eligible. The route gate allows one exact POST only after the durable submitting transition and user confirmation. Redirect bodies are never forwarded; only an explicit separate GET to a recognized same-posting receipt URL is attempted after a suitable 302/303. Unsupported redirects or missing confirmation become uncertain, not successful. Some legitimate ATS sites will not function with these constraints. Do not bypass their protections.

An employer/tenant must be explicitly approved only after checking that automated assistance is permitted. Permission to discover a job is not permission to submit. No provider is automatically approved for applications by discovery. The user must review the actual live posting, constraints, answers and attachments and type the exact requisition confirmation phrase for each submission. No unattended bulk submission, reusable blanket approval, background daemon or CAPTCHA evasion. The first real workflow test must be an isolated dry run; a live submission only for a job the candidate actually intends to apply for.

## Local answer approval

Use the reviewed original resume/material approval from Pass 3. The answer approval is independent, local and content-addressed. It contains only allowed contact fields, explicitly attested US work-authorization booleans if supplied, exact approved employer routes and optional job-specific answers. No passwords, EEO values, government IDs or account credentials are copied from profile.json. A draft may suggest first/last name from the existing full name, but the user must correct and explicitly approve the draft. No inference of work authorization from general target-country profile fields. No invented skills, salary, years, sponsorship, degrees or eligibility answers.

    $env:JOBGETTER_ROUTING = '1'
    $env:APPLYPILOT_DIR = "$env:LOCALAPPDATA\JobEngine-pass4"
    python -m applypilot.jobgetter_apply draft-answers
    $answers = "$env:APPLYPILOT_DIR\jobgetter-private\applications\draft-answers.json"
    notepad $answers
    python -m applypilot.jobgetter_apply approve-answers $answers --confirm

The draft uses a schema of version, facts, approved_routes, and job_answers. A purely synthetic example:

    {
      "version": 1,
      "facts": {
        "first_name": "Example",
        "last_name": "Candidate",
        "email": "example@example.invalid"
      },
      "approved_routes": ["greenhouse:example"],
      "job_answers": {
        "ats:greenhouse:example:12345": {
          "A specific non-sensitive question from that posting?": "Reviewed actual answer"
        }
      }
    }

The example route is not a real authorization. Add exact provider:tenant entries only where access is permitted. US work authorization can be explicitly attested with authorized_us and sponsorship_us booleans after review. Job-specific answer keys are exact displayed labels scoped to a specific requisition; do not reuse answers out of context. A native select option must match the approved answer text exactly and uniquely. Unrecognized and non-explicitly-optional fields block submission. Required sensitive fields, consent and legal attestations must be handled by the candidate. This implementation does not automatically opt in or out of demographic disclosures. No LLM is involved in application answers.

## Operational workflow

    python -m applypilot.jobgetter_apply queue --min-score 8
    python -m applypilot.jobgetter_apply inspect --url "EXACT_STORED_JOB_URL" --min-score 8

Queue means eligible for inspection, not authorized to apply. Inspection uses GET and DOM reads only; it does not type answers, upload a resume, click submit, or reserve the application. It reports supported fields and blockers, never claims a job was submitted.

If live posting title or identity differs, manual review is required. If description, location or salary differs from the stored posting, refresh explicitly (only for an exact supported route), then rescore and prepare again:

    python -m applypilot.jobgetter_apply refresh --url "EXACT_STORED_JOB_URL"
    applypilot run score tailor --min-score 8

Refresh archives the previous posting, score and legacy artifact pointers in a local history table. For this explicit refresh only, it clears stale score and legacy material pointers from the active job row; files are not deleted. This prevents stale protected legacy material pointers from blocking new scoring. It does not alter jobs with applied or unresolved attempt history.

After a successful inspection, the candidate can initiate one reviewed submission:

    python -m applypilot.jobgetter_apply submit --url "EXACT_STORED_JOB_URL" --min-score 8

This requires an interactive terminal, shows current posting text and approved answers locally, and requires typing SUBMIT followed by the actual requisition ID. Avoid logging/transcribing this interactive review because it shows private answers locally. After confirmation, it checks the live job, approved sources, material hashes and answer snapshot again; reserves exact identities transactionally; fills the form without writes; and durably records submitting before the one click. If the page changes or required fields cannot be resolved before the click, it returns a review-required outcome. After a click, failure to observe positive confirmation is uncertain.

In JobGetter mode, applypilot apply without a URL lists the queue. applypilot apply --url URL --dry-run inspects. applypilot apply --url URL initiates the reviewed single-job workflow. Legacy batch, continuous, prompt generation and old manual-status shortcuts are disabled in this mode. There is no unattended submission switch. No generated legacy resumes are accepted.

## Durable application history

The application ledger stores attempts, exact identity reservations and state transitions. It blocks matching already-applied jobs, reserved attempts, in-progress legacy records, confirmed submissions, manual applications and unresolved attempts. Both recognized ATS requisition keys and normalized URLs are tracked. Matching different URLs with no common known requisition remains a limitation; record both posting and application links when available.

Record manual applications you actually submitted (including before discovering the posting):

    python -m applypilot.jobgetter_apply record-manual --url "EXACT_POSTING_URL" --application-url "EXACT_APPLICATION_URL" --confirm

Omit application-url if unavailable. Manual records are explicitly user-attested, distinct from automated receipt confirmation.

    python -m applypilot.jobgetter_apply status

If a process crashes, first ensure all application processes are stopped, then:

    python -m applypilot.jobgetter_apply recover --confirm-no-other-process

A previously submitting row becomes uncertain; a previously reserved row becomes reserved_recovered. Both continue blocking duplicate attempts until the actual external outcome is established. Only after checking the employer receipt or other evidence, use:

    python -m applypilot.jobgetter_apply reconcile ATTEMPT_ID --outcome applied --confirm
    python -m applypilot.jobgetter_apply reconcile ATTEMPT_ID --outcome not-submitted --confirm

Use exactly one outcome, never assume a timeout means no submission. A positive, same-posting confirmation heading after a successful HTTP request is the initial automated evidence; no email access or verification is attempted. A manually observed result can be reconciled by the candidate.

## Cover letter tone update

Default cover wording now omits the salutation and uses shorter conversational sentences. The exact approved claim excerpts remain locked. Other styles can be chosen when approving source material: --cover-style direct (default), hello, formal or brief. Brief uses a short neutral paragraph without claims. No model-written facts or invented company enthusiasm. Material assembly version 2 deliberately invalidates older generated bundles; re-run preparation after updating. This is a tone improvement, not a promise of fully personalized writing.

## Validation and remaining work

Offline fixtures test route boundaries, live GET parsing, unknown screening answers, native form planning, consent gates, exact file/answer approval, duplicate history and durable uncertain/confirmed/cancelled transitions. A real Chromium fixture uses synthetic local route responses to exercise native controls and a mocked confirmation without contacting an employer. The network gate is separately unit-tested. CI installs Chromium and runs all suites on Python 3.11/3.12. Actual live Greenhouse/Lever form shapes, permissions, receipt conventions, Windows interaction and throughput remain unverified. No live application has been performed. Native-only support may be limited, particularly for modern JavaScript ATS forms. Do not describe all recognized ATS formats as application-enabled.

Pass 5: one-click launcher, persistent review queue, daily budgets, independent source schedules and clear reports. Preserve explicit per-job confirmation and unresolved-submission holds. Pass 6: real read-only browser dry runs and controlled end-to-end Windows tests, then review before any deployment. Only the owner merges PRs.
