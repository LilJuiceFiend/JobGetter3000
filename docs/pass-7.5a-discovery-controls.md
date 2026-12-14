# Pass 7.5a — JobSpy discovery controls

Prioritize discovery access before the remaining application handoff work.

- The Windows installer already installs the discovery extra, including python-jobspy. The source panel checks package presence and version. Presence is not a live capability test.
- Each JobSpy board has a permission record and separate enable/disable control. Document actual source authorization before enabling. A login or personal approval does not supply authorization. Legacy blanket opt-in alone is no longer sufficient. Existing search queries, daily limits and other sources are preserved, and exact config backups are retained.
- Display last result, last success, cumulative new jobs, and active provider pauses. No cooldown reset, CAPTCHA bypass, or proxy evasion; the routed JobSpy path does not use a configured proxy. No live board requests are made by the settings screen.
- Use manual import for a posting found in a normal browser, with source, title, public HTTPS link, optional employer link, salary/location and description. Only retain information you are permitted to use. An excerpt is not treated as a full job description. Imports go through the existing policy and duplicate detection, preserving existing job records.
- Run discovery only consumes discovery budget, not scoring/material budget. Imported jobs can be scored through the existing scoring action.
- Offline CI discovers all test_jobgetter_*.py files, including the previously omitted career and creative regressions.

The standard public ATS and feed paths remain unchanged. Actual JobSpy source success and permission cannot be established by offline CI. No new sources are enabled automatically, and this pass does not add an official partner API, account/session access, automatic applications or the remaining readable-folder/answer-sheet handoff features.
