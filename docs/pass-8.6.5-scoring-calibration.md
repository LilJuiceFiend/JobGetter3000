# Pass 8.6.5 — scoring calibration

## Evidence and audit

The supplied screenshots report 5,118 listing rows / 5,072 distinct identities,
4,893 legacy assessments lacking current provenance (4,800 locally active),
115 current precise assessments below the 9.5 threshold, 110 unscored,
4,913 historical-score exclusions, six recovered Dice descriptions and six
successful scoring attempts. These are reported snapshot counts, not a
database export. Stage counts and identity/row denominators must not be
conflated. No real score distribution, model comparison or calibration result
has been fabricated.

The current weighted prompt asks the model for integer 0–10 ratings of
technical, transferable and seniority evidence, plus actual gaps. It does
not define intermediate rating anchors in detail, and direct/adjacent skills
could be penalized twice by a model. It explicitly forbids invented experience,
distinguishes mandatory and preferred requirements, and asks the model not
to penalize pay/location. The parser calculates those two axes deterministically.
Weights remain technical 35%, transferable 25%, seniority 15%, pay 15%,
location 10%. The rounded review score is not the raw autonomy score.

Consequences: a salary rating of 6 (unknown) alone limits an otherwise perfect
fit to 9.40; remote unspecified scope rated 8 alone limits it to 9.80;
combined maximum 9.20. A technical 9, transferable 9 and otherwise perfect
score yields 9.40. Therefore, zero 9.5 scores does not demonstrate model
failure. Explicit compensation and geography holds remain separate. Do not
raise ratings, round to eligibility or change the rubric without evidence.
No production prompt/weight/version change in this pass, so validated prior
provenance is not globally invalidated.

Ordinary routing is cloud-first with fallback to Ollama and may use a shorter
approved summary for cloud versus full resume, approved career facts, or
private feedback locally. Such results do not isolate model effects.
Paired calibration deliberately sends the *same approved cloud summary*
and posting to both providers (Ollama receives its normal /no_think prefix).
The exact configured primary Gemini score model is tried once, with no
alternative cloud/local fallback. Missing key/summary or local-only career
setting blocks the run. Cloud requests use shared rolling quota reservations;
429, 401/403 and server failures defer the model; quota/cooldown failures are
incomplete pairs. No real live provider comparison has been run here.

## User workflow

- Shadow Trials > **Reassess recent legacy scores**: confirmed, scoring-only
  batch of up to 25 or the configured lower scoring cap. Includes stale
  historical assessments (including low or zero), only recent publication or
  discovery with unknown publication, complete context, relevant technical
  vocabulary or configured query terms, no current provenance. Prior score
  does not order or gate this cohort. .NET terms boost priority within
  freshness. Historical decisions/materials, duplicates, closed/archive,
  known pay-floor/deterministic rejections, retry backoff and application
  history stay protected. Check posting digest, prior score/provenance and
  guards again before storage. Valid replacement retains previous evidence
  through normal score history. Does not automatically reprocess the backlog.
- **Run paired calibration**: explicitly confirm sharing approved cloud
  summary and selected public posting text. Choose 2–10 cases including
  two synthetic controls, a candidate-summary positive probe when capacity
  permits, and selected fresh technically relevant stored postings irrespective
  of prior score. Two scoring work units per case; configured scoring cap
  can reduce this, and fewer than four units means no run. No enrichment,
  discovery, material generation or submission. No score or provenance is
  written from pairs. Synthetic positive/negative use a fixed synthetic
  profile with matching C# and mismatching COBOL descriptions; the real
  summary probe has no guaranteed expected score. Positive/negative control
  observations measure the raw threshold, not application eligibility.
- Current validated raw histogram, component histograms, total deductions
  in basis points, deterministic pay/location ceiling counts, legacy rounded
  and stale raw histograms (separate), and bounded hashed-reference examples
  are inspectable even without model calls. Paired reports contain only
  reference/input hashes, numeric components, gap counts, validated raw
  scores, model names and error classes, never prompt/response text or private
  notes. Incomplete comparisons are not treated as disagreement or agreement.
  Paired results are saved in existing operation reports, not application
  evidence. Controls do not count toward shadow qualification.

Policy unchanged: raw 9.5/10, maximum 50 applications/day, $110,000 remote
annual, $60/hour remote contract/1099, no undisclosed compensation, verified
publication under 24h prioritized; geographic and travel rules and unapproved
white/yellow amounts preserved. Unattended submission remains disabled.
