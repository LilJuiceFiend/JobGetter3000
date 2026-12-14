# Pass 7.3: Career knowledge

The original resume is a starting point, not an exhaustive account of the candidate's experience. This pass adds a local versioned evidence library for scoring now and grounded document composition in Pass 7.4. It contains no invented or prepopulated personal facts.

## Workflow
1. Open Career knowledge in the local browser interface.
2. Import clearly delimited single-line bullets from the existing candidate-approved resume snapshot as drafts, or add facts individually. Wrapped or ambiguous bullets are not imported; enter them manually.
3. Review exact statement, context (employer/role/project/date/scope), category, evidence type and private factual basis. Explicitly attest to the fact before approving it.
4. Direct experience is actual experience within the stated context. Transferable experience is adjacent knowledge, not experience with the requested tool. Learning is study/personal practice and not automatically professional experience.
5. Revisions preserve stable fact IDs and history. Editing into draft or retiring stops future use of that supplemental fact. Previous scores, material bundles and original resume remain unchanged.
6. Choose local-only scoring to use the richer candidate context without calling Gemini. By default cloud-first behavior remains unchanged; the cloud sees only the separately approved anonymized summary, and local fallback can use relevant approved facts. Use Reassess fit and Score pending jobs to refresh a particular job.

## Evidence and privacy
Facts live in SQLite, in the existing private data directory and normal database snapshots. Candidate attestation is not third-party verification. Private factual-basis notes are not included in scoring prompts. A deterministic relevance selector supplies a bounded subset of approved facts to the loopback Ollama model; scores identify fact revisions supplied, not which facts were actually relied on. Cloud context never contains library contents unless the candidate independently includes them in their approved cloud summary. No fact writes are permitted during an active GUI run. Only the current approved revision is eligible.

## Practical prompts for capturing experience
- What applications, APIs, integrations and services did you personally implement or maintain?
- What data stores, schemas, queries, migration work or data quality problems did you handle?
- Which tests, deployments, CI/CD processes, debugging or incidents did you own?
- Which tools did you actually use, versus learn or encounter in adjacent work?
- What measurable outcomes can you substantiate? Qualitative outcomes are acceptable; do not invent numbers.
- What projects, training, certifications or domain knowledge are missing from the resume?

## Deliberate limits
No rewriting or automatic claim generation yet. No uploads, no new external services, no invented facts, no automatic modifications to the separately approved cloud summary. No change to old bundle validity; if an original resume statement is wrong, correct and reapprove the original separately. Library revisions are not retroactive changes to historic scores or materials. The selector uses lexical overlap, not a semantic guarantee, and local-only throughput needs measurement on Windows. The fact revision records provide a foundation for claim-level validation in 7.4; they do not yet independently validate model-written sentences.

Regression tests cover exact imports, deduplication, draft/approval/retirement, revision conflicts, scoring privacy, local-only routing, bounded retrieval and private API authorization. JavaScript syntax checked; full CI and real Windows use remain to be verified.
