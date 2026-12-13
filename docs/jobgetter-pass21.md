# JobGetter3000 — Pass 2.1: Expanding and learning discovery sources

This pass stacks on Pass 2 (PR #2). It changes discovery in opt-in JOBGETTER_ROUTING=1 mode. The live Windows installation, job database, profile, and resume have not been changed.

## Coverage, not marketing numbers

The packaged seed is 378 distinct board identifiers from the MIT-licensed ConorsCode/open-jobs-data directory (source URL and original blob SHA embedded in ats-seed.json; license retained at docs/licenses/open-jobs-data-MIT.txt). Combined with the eight Pass 2 starter boards and inherited Workday registry, there are 428 unique candidate employer board identities before learning from local jobs. Static counts: Greenhouse 269, Lever 13, Ashby 71, Workday 52, SmartRecruiters 6, Recruitee 5, BambooHR 2, Workable 4 and Personio 6. The seed contains identifiers, not copied job listings, and does not establish current availability, US eligibility or .NET relevance.

The board catalog lists 20 distinct broad sources. Eleven have implemented adapter paths:
* Default public interfaces: Dice (official MCP), Remote OK, Remotive and Jobicy.
* Existing JobSpy paths, explicitly opt-in and only where access is permitted: Indeed, Google Jobs, LinkedIn, ZipRecruiter, Glassdoor. JobSpy can mask upstream errors or return incomplete results. No attempt is made to bypass restrictions.
* Credentialed API paths: USAJOBS and Adzuna. No paid subscription is assumed; obtain and review appropriate personal-use credentials first. Adzuna estimated salary is not treated as confirmed salary.
* Monster, Built In, Wellfound, CareerBuilder, GovernmentJobs, IdahoWorks, Hacker News and Himalayas currently have local manual-import paths, not automated polling. We Work Remotely requires permission; its published guidelines restrict job search services. Do not import or fetch in violation of provider terms.

Automated employer adapter variants exist for Greenhouse, Lever (US/EU), Workday, Ashby, SmartRecruiters, BambooHR and Recruitee. Greenhouse and Lever are the default public feed candidates (282 seeded identities). The other five require explicit provider/employer permission and local configuration before polling; Ashby specifically does not support aggregating from its ordinary job postings API, so do not enable it without appropriate authorization. Workday and BambooHR list endpoints are undocumented/inherited, may change, and must not be treated as guaranteed access. BambooHR currently imports listing metadata rather than fetching full detail. iCIMS, Workable, Personio, Breezy, Teamtailor, Taleo and other recognition-only formats are not claimed as automated adapters.

The URL recognizer recognizes public employer portal URLs on 13 platform families (Lever has two regions). It validates exact host boundaries and tenant/site tokens; Workday recognition uses the public company.wdN.myworkdayjobs.com/[locale/]site form, not arbitrary workday.com login/internal hosts. It learns from stored posting/application URLs, direct feeds and local URL imports. It does not enumerate subdomains, crawl unrelated hosts, or automatically probe newly discovered approval-required providers. Public directories can be imported or replaced with an attributed, reviewed source.

## Scheduler

Source rows, provider cooldowns and discovery-run reports persist in SQLite alongside the jobs table. No destructive migration. Each board identity is independent. A run alternates due broad sources and up to 60 due employer boards (configurable up to 200), using a default 300-second soft discovery budget. The budget is checked between sources; individual calls can extend it. HTTP request timeout is 20 seconds; Dice has an additional bounded MCP session, and JobSpy is a legacy external library, so this is not a hard deadline. No concurrent daemon or background automation is installed.

Priority blends prior accepted new-job yield and historical fit >=8 results associated with that board. Roughly a third of available slots is reserved for due revisits while new boards remain untested. Successful broad boards and higher-yield employer boards are eligible again after 24 hours; lower-yield employer boards after 72 hours. Unsuccessful calls get exponential backoff; 429/401/403 pause that provider, including remaining claims in the same run, respecting longer valid Retry-After values. Queries rotate across attempts; Dice uses up to four query/location combinations and the first page of up to 50 results each. Workday and SmartRecruiters details are capped to ten per source visit; incomplete existing records can be upgraded by a later source without overwriting scored, tailored, or applied history. No automatic closure inference from incomplete/capped search results.

Coverage reports separate registered, attempted, successfully fetched, last-day successes, and new jobs. A successful HTTP empty list is not proof of a valid current employer. Legacy JobSpy may hide errors. No live source was tested from the development environment. New-source learning is local only.

## Local configuration and use

Merge this optional section into your existing searches.yaml. Do not overwrite your existing search queries, profile or database.

    jobgetter:
      direct_feeds: true
      seed_employers: true
      max_employers_per_run: 60
      discovery_budget_seconds: 300
      dice: true
      public_job_feeds: true
      # Enable only sources you have permission to access:
      allow_jobspy: false
      approved_ats: []
      # disabled_ats: [lever]
      # disabled_boards: [remoteok]
      # public_boards:
      #   - provider: greenhouse
      #     token: example

public_boards now adds candidates rather than replacing the registry. direct_feeds:false disables all employer polling; seed_employers:false prevents importing the packaged 378-company seed (it does not delete existing rows). workday:false disables Workday. The old broad smart-extract crawl is no longer scheduled in expanded mode. Keep existing board lists for permitted JobSpy use; allow_jobspy:true explicitly enables them.

Install the optional dependency set in a separate development checkout: pip install -e '.[dev,discovery]'. If you only want direct feeds and Dice, pip install -e '.[dev,feeds]' suffices. Set JOBGETTER_ROUTING=1 and APPLYPILOT_DIR to the intended isolated test data directory. No live browser applications are enabled.

    python -m applypilot.jobgetter_sources seed
    python -m applypilot.jobgetter_sources status
    python -m applypilot.jobgetter_sources import-urls employer-urls.txt
    python -m applypilot.jobgetter_sources import-jobs monster manually-exported-jobs.json
    applypilot run discover
    python -m applypilot.jobgetter_sources status

URL file: one public employer career URL per line. Manual job JSON: array of objects with url and title (required), location, salary, full_description, and application_url (optional strings). Supply only lawfully obtained job information; import never visits that board. An imported row is not proof of an active opening. Preserve source attribution and original application links. Source listings without usable descriptions are held for manual review rather than scraping their sites. Long summaries are still provisional, not verified full descriptions. Pass 4 must verify availability, eligibility, original links, source terms, and the user's authority before any real submission. No posting data should be redistributed or committed. Do not automate applying through third-party boards that forbid such use.

Optional keys: USAJOBS_API_KEY and USAJOBS_EMAIL; ADZUNA_APP_ID and ADZUNA_APP_KEY. These stay in process environment/local secrets, never Git. Dice needs no key for basic read-only searches. Authentication failures pause the source.

## References

- Dice official MCP: https://www.dice.com/about/mcp
- Remote OK: https://remoteok.com/faq
- Remotive: https://github.com/remotive-com/remote-jobs-api
- Jobicy: https://jobicy.com/jobs-rss-feed
- USAJOBS: https://developer.usajobs.gov/api-reference/get-api-search
- Adzuna: https://developer.adzuna.com/docs/search
- Greenhouse: https://docs.greenhouse.io/job-board.html
- Lever: https://github.com/lever/postings-api
- Ashby: https://developers.ashbyhq.com/docs/public-job-posting-api and https://developers.ashbyhq.com/docs/integration-partners
- SmartRecruiters: https://developers.smartrecruiters.com/docs/posting-api
- Recruitee: https://docs.recruitee.com/reference/intro-to-careers-site-api
- WWR restrictions: https://weworkremotely.com/api-terms-and-guidelines
- Directory: https://github.com/ConorsCode/open-jobs-data

## Validation and follow-up

Offline tests cover vendor host recognition, malicious lookalike rejection, seed counts and idempotence, history-based priority, persistent cooldowns, Dice payload normalization, public feed mapping, fixed-host Workday calls, manual imports and actual scheduler attempts using fake HTTP. CI includes Pass 1 and Pass 2 suites on Python 3.11/3.12. The development container cannot resolve github.com, so CI must provide execution evidence. Live MCP/API response compatibility, source-specific permissions and real yield require isolated testing. Existing job data remains untouched until a local rollout.

Pass 3 should implement verified claims and truthful materials. Pass 4 must enforce source-specific application policy, current availability, truthful eligibility, duplicate avoidance and verification. Pass 5 can automate scheduling and reporting with a single launcher. No automatic merging or production deployment.
