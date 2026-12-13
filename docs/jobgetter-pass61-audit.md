# Pass 6.1 — Integration audit and release gates

Status: IN PROGRESS / NOT DEPLOYABLE. This is the first subpass, not a comprehensive acceptance report.

## Verified repository history
PRs #1–#7 all report merged. Main at bc8c5ac0fcfe0eb5b1ea7a93813fcbb7d39658df is the Pass 5 merge, with tree 7d08c7cd6a37a579d9f3d3d0e49ec0543943dd54. That tree is identical to PR #6 head f9b4f74da2dbc32c1acd4a1065a6cd3536da3351. PR #7 merged into the Pass 5 branch rather than main; its merge 54ab9b82984ab90d4bbd850b456e57979514f47c has tree 526646797ab933ecca324ca3bc9dbe0f3f60cba3. The first audit commit 88f708cba7bf6c43623c4adce740d2e3fe85edb8 uses that exact tree with main as parent. No existing branch or PR was merged or changed.

Final PR-head JobGetter regression runs: #1 49059281790, #2 49060782796, #3 49062559006, #4 49063337013, #5 49065439538, #6 49066436196, #7 49068212973. All reported success. For #7 the Python 3.11/3.12 regression jobs installed Chromium and ran all seven suites; Windows parsed both launcher scripts. These are historical CI results, mostly synthetic, not live service or Windows installation proof.

## Repairs in this subpass
- Integrate the previously omitted GUI onto main's content in a dedicated branch.
- Explicit refresh may accept a changed title only on the same verified requisition, with existing route/policy checks, history preservation, and score invalidation. Inspection/submission still rejects a changed title. Previously refresh itself rejected the title change it was meant to repair.
- Expose an explicit confirmed posting refresh on eligible GUI job cards; still read-only against employer and no application submitted.
- Skip already-scored incomplete rows in direct enrichment rather than spending an attempt on a row the UPDATE cannot modify.
- Added regression cases to existing suites. New CI must pass before promotion.

## Findings and remaining gates
- Daily enrichment intentionally supports only recognized Greenhouse/Lever routes. Incomplete broad-board jobs without a supported direct link may remain unscored and only a limited manual sample is shown. Measure actual end-to-end funnel before celebrating registry breadth.
- Pass 2.1 reports 428 candidate employer boards and 20 cataloged broad sources, not verified live coverage. JobSpy may conceal upstream errors. No fresh live yield, model throughput, or source permission claims established in this subpass.
- UI searches only bounded queue/history snapshots, not the whole inventory. Per-job route approval, answers, materials, and fresh inspection are required. No general-purpose autofill or batch submission exists. Quantify time per completed review and manual handoff before widening scope.
- The posting refresh path still requires approved routes and current policy acceptance. A changed posting needs later scoring/material stages and may encounter exhausted daily budgets. Unknown and unsupported forms remain manual.
- Existing original-only GUI approval may replace optional claims-library approval. The source and PDF need actual user-format testing. Legacy generated materials are not trusted.
- Router defaults to jobgetter:latest; original install default qwen3:14b. Verify actual installed models and explicit JOBGETTER_LOCAL_MODEL before migration. Cloud configuration and anonymized summary must be verified locally; no cloud calls until approved. The dotenv CWD fallback also requires review for isolated deployment.
- Original Windows root and data directory are distinct in recovered setup; APPLYPILOT_DIR must point directly at the directory containing profile.json/resume.txt/searches.yaml/applypilot.db, not its parent. Previous test installer does not migrate files. Preserve old DB, history, original PDF, profiles/config and shortcut. No live data or secrets belong in Git.
- No local checkout: git clone failed with DNS resolution in audit environment. Source reviewed via connector. No fresh local tests, live employer forms, live API calls, actual resume inspection, GUI visual review, or Windows runs. Full docs, PR diffs, commits and CI logs still need review. No application submitted. No installation changed.

## Follow-on acceptance sequence
6.2 Discovery/model audit: source-by-source attempted/success/unique/relevant/full-description counts; filter and dedup fixtures; recover original benchmark, compare identical corpus and model configuration; report elapsed, requests, costs, failure/fallback and privacy.
6.3 Materials/application audit: adversarial claims/PDF integrity, live public forms read-only, truthful answer and exact destination checks, uncertain outcome recovery; measure manual work; design convenient supported handoff without defeating provider restrictions.
6.4 Integrated browser and operations QA: real UI on isolated dataset, concurrency, interruption, persistent budgets, stale-state recovery, accessibility and full workflow with mocked external submissions; distinguish this from real employer compatibility.
6.5 Windows migration: identify actual paths and models; stage separate checkout/venv/data, SQLite online backup and integrity/count comparison, original files and hashes preserved, no overwrite of original shortcut, rollback and explicit owner acceptance. Run isolated no-submission pilot and compare daily human minutes with prior manual baseline. Only owner can merge or switch installation.

Release gate: no production-ready label until concrete acceptance results, not just unit tests.