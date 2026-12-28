# Pass 7.11 — Job listing lifecycle and freshness

Review urgency is independent of model fit, preferences, rejection decisions and application history. The priority adjustment is added to the existing ranking within each review stage and to preliminary scoring/enrichment priority. Existing eligibility gates and application-ready workflow ordering remain intact.

| Age (elapsed since known publication; first discovery only when unknown) | Default adjustment on 10-point ranking |
|---|---:|
| Exact publication timestamp less than 24 hours ago | +1.5 |
| Calendar date today, time unknown | +1.0 (does not assert <24h) |
| Other publications less than 7 days ago | +0.5 |
| 7 to <14 days | 0 |
| 14 to <30 days | -0.5 |
| 30 to <60 days | -1.0 |
| 60+ days | -1.5 |

Unknown publication dates receive no positive timestamp boost; they age using first discovery. Rediscovery updates last seen, never first discovery or fit. The earlier credible publication date is retained (a more precise timestamp for the same date may refine a date-only record). Publication date availability varies by source. An updated date must not be mistaken for the original publication date. Existing databases migrate additively, retaining all records; legacy last-seen defaults to original discovery and no historical proof of availability is invented.

## Expiration and review

- At 30 days a posting needs positive availability verification within 7 days; at 60 days that window tightens to 3 days. Otherwise it is archived, **not** called closed. Already applied/in-progress records and existing feedback, scores, documents, deduplication links and review decisions are preserved. Archived jobs leave review, needs information, normal scoring, enrichment and preparation. Previously rejected/dismissed/linked jobs do not become eligible simply because they reappear.
- Review has an **Expired / archived only** toggle and displays posting age/basis, last positive verification, availability, freshness adjustment and queue status. Expire archives manually without treating the job as a bad match. Posting closed is separate. Revalidate queues an exact, permitted public ATS check; Confirm active is a candidate attestation after opening the exact posting. Confirmed closures remain closed until the candidate explicitly reopens them. Age archives may return on positive employer verification; manually expired listings remain archived unless explicitly revalidated or confirmed active.
- Background verification is a separate stage in full runs and continuous mode. It uses the existing safe Greenhouse/Lever/Lever EU exact-requisition GET routes, not arbitrary HTML scraping. Public employer feed sightings of the exact same identity/title also establish positive evidence. Broad-board rediscovery is only a sighting. Missing search results, 404, redirects, timeouts and authentication/rate-limit failures are not closure. Explicit HTTP 410 on an exact employer API route is treated as a confirmed removal. A failed check does not erase a recent positive verification. The provider pause registry is shared with discovery, Retry-After is honored, and request cadence is bounded by a persistent per-job cooldown plus one GET per provider per batch. Old automatic archives stop being polled after seven days in the archive; rediscovery or a manual request can still revalidate them.
- For providers without supported exact routes (including Dice/LinkedIn without an ATS URL), open the listing and use Confirm active or Posting closed. No new scraping permissions or APIs are assumed. Revalidate will report manual verification required for such a posting.

## Settings

The GUI Settings & approvals page exposes `verification_jobs` (default 5 per full cycle; 0 disables independent checks), `fresh_hours`, `fresh_days`, `aging_days`, `stale_days`, `archive_days`, `verified_days`, `old_verified_days` and `fresh_boost_tenths` (15 = +1.5). Existing search configuration remains valid. Thresholds must be ordered, and the old verification window cannot exceed the stale window. Verification has its own work accounting; freshness doesn't trigger a new model assessment.

First run/refresh performs the age-based cleanup locally. No changes are applied directly to the user's workstation database from this development environment. For additional verification, run the full search cycle or continuous mode.
