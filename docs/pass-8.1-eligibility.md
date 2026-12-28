# Pass 8.1 — Eligibility and precise score provenance

Pass 8.1 is a **screening-only** implementation of the [approved Pass 8.0 policy](pass-8.0-autonomy-policy.md). It does not select a job for submission, change approval/inspection actions, submit applications, or enable unattended submission. A positive result means the stored posting passes this initial policy screen, not that the current employer posting, qualification claims, answers, materials or route are independently verified. Passes 8.2–8.7 remain required.

## Score provenance and migration

The existing rounded `fit_score` and score reasoning remain the manual-review score and display. New weighted assessments also persist integer `fit_basis_points` (950 = 9.50) and `fit_provenance` (JSON). Provenance records the scoring algorithm version, raw/rounded scores, components, unresolved gaps, model and route, exact posting SHA-256, assessment timestamp, scoring-policy hash, candidate-evidence fingerprint and actual input-message hash. No new resume or private prompt text is stored in provenance. The current candidate fingerprint includes the original resume, approved career revision and local-only setting, and the approved summary when the cloud route was used. The input hash includes the exact selected context and prompt. Changing the posting, candidate evidence or scoring policy invalidates autonomy screening. New hourly contract/1099 assessments give a full compensation component when an explicit USD hourly rate meets the approved $60 floor; legacy triage and manual decisions are unchanged.

Additive job columns and score-history columns are initialized on upgrade. No historical assessment is inferred from prose or rounded numbers, no automatic rescore requests are added, and no existing job or application is deleted. Use the existing **Reassess fit** action for an individual visible job when it is worthwhile. A pending reassessment holds screening; older score/provenance remains in score history after replacement, and exact-posting refresh saves the previous snapshot. Reassessments and existing routine scoring still use their usual limits. A legacy integer-only score can remain in manual review indefinitely.

## Local configurable policy

The independent `jobgetter.autonomy` namespace in the existing local `searches.yaml` is optional; missing keys receive the following approved defaults. This is separate from manual operations settings (including their current daily reviewed-attempt limit); the future 50/day cap is recorded here but transactional application enforcement remains Pass 8.3. No configuration can enable submission in this pass. Stop JobGetter before editing YAML; restart/refresh afterward. Unknown keys, invalid types or unsupported versions hold screening rather than changing manual review behavior.

```yaml
jobgetter:
  autonomy:
    version: "8.1"
    minimum_raw_fit_basis_points: 950
    maximum_daily_applications: 50
    minimum_remote_annual_salary: 110000
    minimum_remote_contract_hourly: 60
    minimum_remote_1099_hourly: 60
    allow_undisclosed_compensation: false
    prioritize_postings_under_24_hours: true
    max_business_trips_per_year: 2
    white_onsite_hourly_proposal: 65
    yellow_onsite_hourly_proposal: 72
    white_onsite_hourly_effective: null
    yellow_onsite_hourly_effective: null
    onsite_annual_salary_effective: null
    unattended_submission_enabled: false
```

Merge this namespace into existing YAML; do not replace the rest of the file. The settings page displays effective screening policy. On-site proposal fields are not approval; even if entered into effective fields, all routine on-site/hybrid remains held until geographic boundaries, compensation scope and transit validation are approved and implemented. The private map fingerprint, colors and user corrections remain as in Pass 8.0. All US locations are eligible for remote work, including red/black areas, subject to the candidate's actual allowed residence. Reasonably compensated business travel up to twice annually remains allowed in principle, but any travel wording without independently reviewed frequency and compensation is held; no monetary definition of reasonable or transit metric is invented.

## Screening and UI

Job review cards and details display **Autonomy eligible — screening only** or **Autonomy held** with explicit reasons and exact fit when the provenance is current. Manual review stages, approvals, adaptive feedback, lifecycle ordering, and application history are preserved. Known publication under 24 hours is exposed as a separate priority flag; the existing Pass 7.11 review freshness ranking remains unchanged. Freshness is never applied to raw fit. Missing or ambiguous pay, unit/type, overlapping ranges below floor, conflicting monetary figures, unclear US remote eligibility, regular on-site/hybrid, travel, legal attestations, unresolved model gaps, stale/incomplete evidence, dismissed/deferred, archived/closed, protected/application conflicts, pending rescoring and high-similarity unresolved duplicate suggestions hold the screen. A fuzzy match never merges or deletes a job. Explicit USD rates with annual units or hourly contract type are required; description-only compensation, uncertain geography and longer-than-scoring-context postings require review.

Recognition is intentionally narrow and heuristic: it can over-hold postings (e.g. unrelated dollar amounts or relocation language), and absence of a recognized restriction is not proof of authorization. Later adapter qualification/live verification and simulator tests must address false eligibility, exact requisition availability, destination permission and independent receipt evidence. This pass does not automatically prioritize a live submission queue because none is enabled. No real application was made.
