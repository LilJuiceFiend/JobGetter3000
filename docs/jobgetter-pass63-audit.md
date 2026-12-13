# Pass 6.3: Truthful materials and practical handoff

Base: merged PR #9, 766b827c46767e3efe8999b94b1a1a1685352b66.
Pass 6.2 live experiment run 49071825219 reported 20 attempts, 19 successes,
195 unique retained postings, 111 duplicates, 143 score-ready descriptions,
16 .NET signals, nine explicitly compatible-looking locations, two disclosed
salary ranges and eight recognized application URL shapes in 38.76 seconds.
These are not qualified or daily incremental jobs. 52 Dice listings were
excerpt-only. No model scoring, eligibility validation or application occurred.

## Materials audit
The assembly path does not call an LLM: source snapshots are explicitly
attested and hashed, approved claim groups can only reorder exact source
bullets, cover wording uses fixed templates plus exact approved excerpts.
Original PDF fallback is byte-identical. This is not third-party verification
of resume facts; the owner must attest to the source and review the text/PDF.
Generic cover wording and limited reordering are intentional tradeoffs. The
new real Chromium regression requires verified reordered resume and cover PDF
using synthetic source data. Actual user PDFs and appearance remain untested.

## Manual-first handoff
Recognized URLs do not guarantee compatible forms. The dashboard can now
download the exact current verified resume PDF, optional cover PDF and cover
text, and copy the cover text. No paths or arbitrary files are accepted from
the client. The request requires the local session and origin, exact job and
bundle ID; bytes are rehashed before returning, no caching. Stale or changed
materials fail closed. A manual record still requires explicit attestation
after real submission, not after opening the posting or downloading documents.
No background submission or automatic consent was added.

## Public form experiment
The new bounded probe uses four public ATS URLs observed in the prior
discovery run, published posting GET and the existing script-disabled browser.
It pauses a provider after restrictions, never fills fields, uploads, clicks,
logs into accounts or sends personal information. Empty synthetic answers
are used only to measure local plan blockers. A successful CI job means the
probe executed, not that employers support automation. Inspect its logged
per-job results. No permissions to automate are inferred. If native form
coverage is low, prioritize safe manual handoff rather than bypass controls.

## Remaining gates
Fresh regression and read-only live probe results pending at authoring.
Actual candidate source/PDF approval, daily incremental yield, local/cloud
model benchmark, full GUI and Windows installation validation, migration
backup/restore, real form permissions and explicit live submission validation
remain outstanding. No changes to the user's existing installation.
