# Pass 7.6c — discovery quality and prioritization

The existing continuous worker now prioritizes unscored and incomplete postings using configured search keywords, compensation and location signals and local discovery date. Title keyword matches count more than description matches. This is a deterministic ordering heuristic, not a fit assessment, and does not reject a job merely for missing keywords. Explicit reassessment requests still take precedence. Discovery date is not publication date or a live vacancy check.

The job review overview prioritizes approved documents and ready-to-apply jobs, and each state filter has its own bounded queue sample. Jobs outside the samples remain stored. Incomplete listings show available salary, location, source excerpt, keyword signals and discovery age. Dice details still require individual selection. Similar normalized titles and compatible locations produce possible duplicate suggestions in details, never automatic fuzzy deduplication.

The source quality table summarizes the stored inventory by provider: discovered, scored, at or above the current fit threshold, awaiting score, incomplete and applied. Historical match rates include closed/rejected jobs and are not current application eligibility or evidence of employer response rates. No division-by-zero estimate is shown for sources without scores.

Direct-employer enrichment failures now have a persistent per-posting-hash retry delay. Access restrictions and 404/410 responses wait at least a day; other failures back off from 15 minutes to a day. Existing provider cooldowns remain intact. Failures do not declare vacancies closed. Other postings remain eligible for processing. No new crawling permission, automated submission, or paid service is introduced.

Synthetic regressions cover ranking, source counts, possible duplicates and isolation of failed enrichment. JavaScript syntax and DOM identifiers are checked. Actual sustained performance, publication freshness, source quality and application response rates need measurement on the real workstation. No automatic freshness sweeps, semantic cross-source duplicate merging, or full pagination are included in this pass.
