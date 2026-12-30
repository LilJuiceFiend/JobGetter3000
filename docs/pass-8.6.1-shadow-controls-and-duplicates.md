# Pass 8.6.1 — Shadow controls and duplicate confidence

## Running a shadow trial on Windows

After this change is merged and your installation is updated using the
normal launcher/install process, open **Shadow trials**. If continuous search
or any other operation is running, the new status explains which operation
owns the lock. Select **Stop current operation safely**, wait for the ready
message, choose a case limit (up to 100), then select **Run local shadow
trial**. Continuous search must be started again manually if desired.

A local trial is a read-only rehearsal of autonomy decisions against stored
postings. It does not fetch new postings, call models, fill forms, upload
documents, or submit applications. Review the resulting cases and record
independent verdicts. Permitted GET-only inspection is a separate, optional
mode; see the Pass 8.6 guide for its strict preconditions. No data from the
candidate's real database was available to this engineering environment;
qualification results and the 100-case target have not been asserted.

## Duplicate confidence

Scores are deterministic evidence weights, not calibrated statistical
probabilities and not job-fit scores. Existing canonical ATS/URL identity
remains a strong signal. In addition:

- 100%: normalized source company, normalized role title and comparable
  disclosed compensation agree exactly, with no explicit conflicting
  requisition or incompatible location. Case, whitespace, punctuation,
  common corporate suffixes and supported pay-format differences are
  normalized. Remote Detroit and Remote San Francisco are equivalent for
  this rule; city is not part of the exact remote identity.
- 95%: matching company/title with overlapping advertised annual salary
  ranges; review, do not automatically suppress.
- 85%: matching company/title with unknown or unparseable compensation;
  review, do not automatically suppress.
- Other similarities use title, employer, pay, location and description
  evidence and remain below 100% without an exact identity.

Distinct requisitions on the same supported employer ATS, or incompatible
nonremote location wording, prevent automatic metadata suppression.
Ambiguous buckets containing contradictory pairs stay visible: an unidentified
mirror must not bridge distinct requisitions. A missing source company or
unparseable pay cannot establish an exact metadata match.

The exact metadata rule recomputes groups without deleting records, merging
database rows or creating manual duplicate links. It keeps applied or protected
history first, then user-rejected history, otherwise favors active, complete,
fresh and higher-fit listings. Suppressed listings remain inspectable in
**Show saved decisions / closed postings**. The duplicate comparison dialog
shows the confidence and supporting evidence. Manual duplicate links and their
existing restoration workflow are preserved; there is no separate override
for the new automatically calculated suppression in this pass.

The review queue, material selection and local shadow sampler use the grouping.
Guarded application checks also check exact duplicate metadata against
protected historical applications/reservations, including at the final claim.
No real applications were submitted or unattended mode enabled.

## Verification and limits

Local regression: 373 passed, 80 skipped (browser environment unavailable),
two dependency deprecation warnings. Browser controls have regression coverage
for the busy, safe-stop and start sequence, subject to Windows/Linux CI.
The exact rule is not proof that an employer has only one opening: differing
requisition IDs are retained, but identical missing-ID openings can be
suppressed. The rule does not establish live vacancy availability or permission.

All approved autonomy thresholds, geographic corrections, freshness priority
and pending white/yellow rate decisions remain unchanged.
