# Pass 8.0 — Candidate-approved autonomy policy

**Audit specification only.** The accompanying [JSON](pass-8.0-autonomy-policy.json) records approved parameters and pending decisions, not runtime configuration. Nothing in Pass 8.0 authorizes a real application, enables unattended submission, changes existing preferences/databases, or bypasses the current interactive confirmation.

## Approved eligibility and ranking

| Rule | Value |
|---|---|
| Unadjusted raw fit | At least 9.5/10 (950 integer hundredths of a point), inclusive |
| Daily maximum | 50 applications; ceiling, not a target |
| Remote salaried role | At least USD 110,000 annually |
| Remote hourly contract (including W2 contract) | At least USD 60/hour |
| Remote 1099 | At least USD 60/hour |
| Undisclosed compensation | Ineligible |
| Posting age | Prioritize known publication timestamps under 24 hours old |
| Remote geography | Every US location eligible; employer must permit the candidate's actual working location |
| Occasional travel | Any US location, including Dallas/Fort Worth, up to twice annually with reasonable compensation |

Use the existing Pass 7.11 lifecycle rules: exact age under 24h gets +1.5 priority, today with unknown time +1.0, other known ages under seven days +0.5, then aging penalties. These affect ranking, **never** raw fit, compensation, duplicate decisions or submission eligibility. Unknown publication age gets no freshness boost; rediscovery is not publication. Archived, closed, rejected, applied, unresolved and linked duplicate listings remain gated according to lifecycle and review state. Do not expire a verified active listing merely because it is old.

Recommended fail-closed interpretation for implementation (not extra approved policy): use the guaranteed lower bound of credible base pay in the correct unit/type; a range straddling the floor, unclear employment type, foreign currency, bonus/OTE-only pay, or conflicting sources requires review. Do not annualize an hourly contract to meet the salaried rule; a missing/ambiguous value cannot pass. Do not infer remote eligibility from an employer headquarters. Required hybrid attendance is on-site, not business travel. Unknown recurrence or travel compensation requires review; “reasonable” has not been quantified. Count at most 50 durable automated attempt reservations per local day (America/Denver for this candidate); report verified submissions separately; consumed quota stays consumed after uncertain outcomes. Clarify whether manual applications should consume the shared cap before activation. No rollover or retry loophole.

The existing rounded score is not enough to prove raw fit. Persist a versioned exact score with provenance before allowing an automated candidate to pass the 950 gate. Explicit disqualifiers and unresolved required facts override fit. Scores lacking provenance are not grandfathered in.

## Geographic map — relocation and routine on-site only

The original candidate-annotated map, `map.bmp` (PNG content, 2660 × 1682), remains in the candidate's private files. SHA-256: `48a189aedb5d1631c3bd30cad093a42c1365f721425b744f3271473d4228f3e0`. The public repository records the interpretation and corrections, not the third-party basemap image. Keep the original unmodified; a later private operator can verify the checksum. This is a policy sketch, not a geospatial boundary dataset.

| Color | Meaning | Remote/occasional business travel |
|---|---|---|
| White | Will relocate; regular on-site permitted in principle | Eligible |
| Yellow | Will relocate; regular on-site only with excellent public transit, no driving commute | Eligible |
| Red | Will not relocate or regularly work on-site | Eligible |
| Black | Strongest exclusion; will not relocate or regularly work on-site | Eligible |

Candidate's explicit corrections override the drawing or any previous interpretation:

- New England generally eligible; **not** a blanket red region.
- Long Island and dense NYC metro: red; Philadelphia: red; Washington DC metro: red.
- Chicago: yellow; Detroit: red.
- Seattle has known suitable transit in principle, but a specific commute still requires validation.
- Dallas/Fort Worth is allowed for reasonably compensated occasional business trips under the same twice-a-year rule; it is not an exception to its relocation/on-site color.

Map orientation (approximate, not machine-actionable boundaries): white covers much of the Pacific coast outside yellow metro areas, Idaho, Utah, Arizona, much of Colorado, western Montana/southern Wyoming, portions of the upper Midwest/Great Lakes, much of the Northeast outside the corrections, and much of Florida. Yellow covers marked metros (including Seattle, Portland, San Francisco, Los Angeles, San Diego, Denver and Chicago), Nevada, parts of Montana/Wyoming/the Plains, parts of the central states including Oklahoma, Arkansas, New Mexico, and Alaska/Hawaii. Red covers much of Texas and the Southeast with marked metro exclusions elsewhere; the black region is in central Texas. Mixed-color states, exact metro boundaries, and uncertain points must be reviewed against the source map, never classified by statewide inference. A future version should establish a candidate-reviewed city/metro list or licensed, georeferenced geometry, including explicit boundary cases.

## Pending: do not treat as approvals

- White on-site hourly proposal USD 65/hour; yellow USD 72/hour. Both must be configurable, initially unset as effective thresholds. Scope across W2/1099, salaried on-site/hybrid threshold and relocation assistance remain to be confirmed.
- No numeric transit time, transfer count, access distance, service frequency, or exact housing location has been approved. Evaluate actual commute and shift accessibility; yellow cannot qualify simply because a city has a train.
- Reasonable business-travel compensation and ambiguous geography require review. No color ranking is permitted to override the red/black on-site prohibition.

Until these on-site decisions and all engineering release gates are resolved, route on-site/hybrid cases to review only; never submit unattended. Remote jobs still require all other gates.
