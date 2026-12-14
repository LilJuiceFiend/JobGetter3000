# Pass 7.5b — permitted discovery expansion

The Discovery Sources page now offers public-feed switches, credential readiness for the existing USAJOBS and Adzuna integrations, employer-specific ATS registration, and search keyword editing. Configuration changes preserve other settings and use the existing revision checks and exact backup mechanism. No new restricted board is enabled automatically.

## Employer registration

Paste a recognized vendor URL (Greenhouse, Lever, Ashby, Workday, SmartRecruiters, BambooHR, Recruitee or a recognition-only platform) and optionally a name. Registration is local and does not fetch the supplied URL. For an optional provider, leave the permission field blank to save the source without authorizing retrieval, or document actual permission for that employer's published API. A provider-wide legacy approval remains effective until separately removed from configuration. Employer-specific permissions are checked before scheduling and can be revoked. Source cooldowns and disabled-provider settings still apply. Newly registered sources become eligible on the next discovery run; not every seeded or recognized ATS is supported. Arbitrary company URLs require a recognized ATS link or manual import.

Reference documentation:
- https://developers.ashbyhq.com/docs/public-job-posting-api
- https://developers.smartrecruiters.com/docs/posting-api

## Public and keyed feeds

Existing Dice, RemoteOK, Remotive and Jobicy can be enabled or disabled. The new optional Jobs Every Hour public JSON integration is off until explicitly enabled. Its documented remote and relevant C#/.NET skill feeds rotate with one request per scheduled run, at most 30 returned records processed. The existing daily source cooldown exceeds the site's hourly request limit. Preserve the original Jobs Every Hour listing URL for attribution. These are listing-only records, not verified full descriptions; manually supply the full text before scoring. Documentation: https://jobseveryhour.com/api/ . Actual availability and relevance are not established by fixture tests.

USAJOBS: request a key at https://developer.usajobs.gov/apirequest/index and set USAJOBS_API_KEY and USAJOBS_EMAIL in the local environment or private data-directory .env. Adzuna: https://developer.adzuna.com/ ; set ADZUNA_APP_ID and ADZUNA_APP_KEY. Confirm plan limits before enabling; no purchase is required by JobGetter. Restart to load credentials. The UI reports presence, not values or validity. Do not commit keys, paste them into chat, or put them in searches.yaml. Adzuna's descriptions remain excerpts and estimated salaries are not used for hard filtering.

Search keywords can be replaced explicitly from the interface, one per line, up to 40 terms. Each saved term gets tier 1. Existing locations, compensation, scoring budgets and job records are preserved.

Himalayas remains manual for now: its current API terms impose attribution, application-link and expiry requirements which deserve a separate implementation. No unauthorized scraper, login automation, or access-restriction bypass was added. The remaining application handoff improvements are still next.

Tests use synthetic fixtures and mock transport, not live provider requests. Real Windows use, API credentials, provider permission and actual job yield require user-side validation.
