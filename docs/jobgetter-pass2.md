# JobGetter3000 — Pass 2: Focused discovery and weighted matching

Pass 1 is merged and its offline regression workflow passed. Pass 2 is opt-in through the existing JOBGETTER_ROUTING=1 mode. No local database, profile, resume, credentials, or installed package was accessed or modified.

## Source strategy

Discovery tries direct public employer feeds first, followed by configured JobSpy boards and a smaller Workday crawl. Direct Greenhouse and Lever feeds use their documented read-only list endpoints, and do not submit applications. The starter registry contains eight employer boards observed with .NET/software postings: Mitratech, Edmentum, NetDocuments, CentralReach, Populate, BHG Financial, Aerostrat and DistantJob. These are discovery leads, not guarantees of current openings, remote eligibility, or candidate fit; live feed responses were not tested in this development environment. Configure additional board tokens locally.

- Greenhouse docs: https://docs.greenhouse.io/job-board.html
- Lever docs: https://github.com/lever/postings-api
- Registry evidence: https://job-boards.greenhouse.io/mitratech/jobs/7930546 ; https://job-boards.greenhouse.io/edmentum/jobs/6255572004 ; https://job-boards.greenhouse.io/netdocuments/jobs/5419946008 ; https://job-boards.greenhouse.io/centralreach/jobs/4435013009 ; https://job-boards.greenhouse.io/applytopopulate/jobs/4962891004 ; https://jobs.lever.co/bhg-inc/b41f1c59-1ddb-48d2-a15e-232324535615/apply ; https://jobs.lever.co/aerostrat/2e063426-3782-481f-bee0-3f04c8d7b8a9/apply ; https://job-boards.greenhouse.io/distantjob/

The source code checks provider access errors, stops direct-feed requests to a restricted provider for the current run, does not retry explicitly reported board access restrictions, and bounds Workday pages/details. JobSpy can mask provider errors internally; a zero-result response is not proof of a successful upstream search. Workday registry endpoints are inherited from upstream, not live-verified. Smart extraction is off by default. Workday is an undocumented inherited API; only use sources you are permitted to access. Disable any provider that disallows automated collection.

Previously, searches.yaml used boards, while JobSpy looked for sites and silently chose three defaults. Both are now supported; boards wins when both are present. Remote flags are considered before filtering. The focused path deduplicates query/location pairs, caps board queries (default 12), caps board results (30 per site), and disables immediate retries. Workday defaults to eight existing multinational/US-oriented employers and two search terms (16 combinations instead of 336 for a seven-query, 48-employer crawl). There may be fewer actual combinations depending on configuration. Search broadening beyond the starter registry is important; these caps are provisional.

## Reversible filters and ranking

Local policy reads compensation.salary_range_min / salary_expectation from profile.json (USD) and configured locations from searches.yaml. Explicit local jobgetter overrides take precedence. No candidate preferences are hard-coded into the public source. Configure salary_floor explicitly if the profile's range is stale. A range above the minimum is never rejected just because it exceeds the target. A single amount, missing range, foreign currency, or unsupported hourly/bonus format is not treated as a confirmed annual maximum. No arbitrary salary numbers are extracted from text.

Clearly incompatible foreign locations, configured excluded roles, and confirmed annual salary maximum below the floor are filtered. Unknown locations, mixed remote/office text, and unknown compensation remain reviewable. Location ratings are heuristic; state restrictions and full job text require verification. Local city/state matching improves the score but does not guarantee a suitable commute. US-focused assumptions can be disabled for other searches. The role regex on direct feeds is intentionally broad for software roles, but may miss unusual titles.

Triage adds two nullable columns to the jobs table via the existing additive migration: jobgetter_state and jobgetter_reason. It never deletes records or silently resets historical scores. Duplicate detection uses normalized posting URL identities and recognizable application URLs, retaining query identifiers such as Indeed jk. It normalizes known Greenhouse/Lever variants. Separate requisitions are retained. Generic application URLs are not used to deduplicate unrelated listings. Cross-ATS or differently formatted identities that cannot be proven equal are not merged. Existing applied/in-progress jobs and jobs with prepared materials are preserved and excluded from active triage queues. Review states remain eligible for scoring; they are not approval to submit.

Weighted matching:
- Direct technical qualifications: 35%
- Transferable experience: 25%
- Seniority/experience: 15%
- Compensation: 15%
- Location: 10%

The model rates the first three dimensions using supplied evidence and reports gaps. Code computes compensation/location and the weighted sum, returning a legacy integer 1–10 score plus a precise result in the benchmark. Strict IDs/types are validated. Missing qualifications are flagged rather than invented or assumed to be disqualifying. Model-assessed gaps, licensing, work authorization, clearance and other mandatory requirements are not automatically verified; application approval must resolve those in Pass 4. Old scores remain untouched until deliberately re-scored. Pass 1's private/cloud split, fallback and quota ledger are preserved. Cloud scoring sends only the manually approved candidate summary and posting excerpts. Do not include personal data in this repository.

## Local configuration

Add this optional section to the existing local searches.yaml (do not overwrite the current file; values below are generic examples and defaults). The rest of the existing query and location configuration stays in place.

    jobgetter:
      direct_feeds: true
      jobspy: true
      workday: true
      smart_extract: false
      max_board_queries: 12
      max_public_boards: 12
      max_workday_queries: 2
      require_us_remote: true
      # salary_floor: 100000
      # salary_target: 120000
      # local_places: ["Example City, ST"]
      # public_boards:
      #   - provider: greenhouse
      #     token: example
      #   - provider: lever
      #     token: example

Setting public_boards to an empty list disables only the direct-board registry. Setting workday_employers to an empty list disables the inherited registry. Explicit boards: [] disables JobSpy board calls. No secrets should be in this YAML if copied to the repository. JobSpy dependencies are an optional install extra: pip install -e '.[dev,discovery]'. For offline tests only, the dev extra is sufficient.

## Validation and handoff

Run the two test suites in a clean checkout:

    python -m pytest tests/test_jobgetter_pass1.py tests/test_jobgetter_pass2.py -q

GitHub CI compiles the package and runs both suites on Python 3.11 and 3.12. Local Git clone was blocked by DNS; actual CI results must be checked. Tests cover policy math, unknown compensation, US/international remote differences, same-title/different-requisition preservation, history protection, direct API normalization and 429 stopping. No live external HTTP calls are made by the tests.

For a live scoring benchmark follow Pass 1's isolated setup, copying the existing local searches.yaml and profile.json to the isolated data directory, NOT into Git. Use an approved summary file. The benchmark reads the source DB read-only and prints the new weights, gaps and flags alongside old scores. For a live discovery test use a separate data folder and run only discover/enrich/score. Compare source counts, time, false positive rate, missing high-fit jobs and duplicate rate. Confirm target compensation from the profile. The actual daily volume and under-five-minute score target are not verified yet. Routing mode uses sequential pipeline stages for consistent triage.

Pass 3: verified claim library, deterministic resume material assembly and original-resume fallback. Existing generated resumes were not trusted, approved, or submitted. Pass 4: safe browser execution and application eligibility checks, including duplicate submissions across manually applied jobs where data is available. Pass 5: launcher, persistent queue management and daily reporting. Pass 6: end-to-end validation and deployment.

Do not use legacy apply or unrestricted generation as a shortcut. Employee #0 retains all merge authority.
