# Pass 9.2 — One Job, One Identity

The duplicate picker now offers **It's this one** on every candidate, including
members of existing groups and past applied/rejected listings. It commits the
association before acknowledging success. Both exact stored posting hashes are
still validated; no application is started by this action.

## Identity and disposition

- The identity graph comprises the existing canonical application URL keys,
  conservative exact company/role/disclosed-pay rule, and explicit user-confirmed
  links. Connected components are transitive. The exact rule still refuses
  ambiguous buckets containing contradictory requisition IDs or incompatible
  locations. Fuzzy match confidence is only a suggestion.
- Legacy manual links are read as edges unchanged. New group-to-group links go
  into the additive `jobgetter_duplicate_edges` table. No source postings,
  original links, documents, score provenance, or application attempts are
  deleted or copied in migration. Legacy derived duplicate flags on retained
  representatives are reconciled.
- Effective precedence is applied, application held/uncertain, rejected,
  deferred, approved, then open. A conflicting rejection remains recorded, and
  a new rejection always prevents a pending submission from being authorized.
  An outstanding defer uses the latest applicable date. Linked listings inherit
  these decisions on rediscovery. An explicitly recorded closure also holds
  the connected identity independently of review decisions.
- Only one retained listing is actionable; an open group prefers usable text
  and the existing freshness/fit criteria. Approval selects the exact approved
  source, never transfers approval or documents to a different posting hash.
  The detail dialog displays available linked descriptions with source attribution
  without silently treating them as verified evidence for another listing.
  The newest valid preference feedback is visible throughout the group and is
  counted once for the learning heuristic.
- **Undo association** (in saved decisions) removes only that explicit edge.
  Remaining confirmed or automatic identity relationships may still hold the
  listings together. Original decisions remain with the original records.
  Previously reserved application identity keys remain in the ledger after undo;
  this is intentional protection against accidental second submissions.
  Restoring a saved review decision explicitly clears review decisions across
  the currently connected identity, but does not erase application history.
- Existing package/route verification, precise autonomy threshold, budgets,
  document approval and guarded POST authority remain unchanged. The reservation
  still owns the complete identity key set and a subsequent join/split invalidates
  a stale POST claim. No unattended submission is enabled.

## Verification

Offline tests cover existing legacy links, group-to-group joins via aliases,
undo, shared and inherited rejection/defer/approval/application disposition,
feedback, description attribution, closure, and stale reservation fencing.
All application claims in tests use fixture data; no real applications.
