# Pass 7.6b — Dice detail enrichment

The Dice search integration deliberately stores summaries as incomplete listings. Previously there was no Dice detail retrieval path; the generic enrichment stage handles only recognized direct employer routes.

Dice's MCP get_job_details tool returns a full description and skills using the search result GUID, not its internal id. Its published tool instructions restrict detail retrieval to specifically user-selected postings, not speculative detail fetching for all search results. Reference: https://glama.ai/mcp/connectors/io.github.DiceHoldingsInc/dice-mcp/tools/get_job_details and https://www.dice.com/mcp-server.

Under Job review > Needs information, select Show Dice postings eligible for full-description retrieval. Click Fetch full description for an individual listing. The request is durable and the continuous worker (or next daily run) processes it using the existing enrichment budget and Dice enablement/cooldown. Existing listings with exact HTTPS Dice job-detail GUID URLs can be selected without rediscovery. Unsupported URL formats still require manual description entry. This pass derives the GUID from that URL format; actual live identity and response compatibility need verification.

Only the selected posting's public GUID is sent to the fixed Dice MCP endpoint. No resume, career facts or candidate data are sent. Returned description is normalized and validated, then saved only if the same posting is still incomplete, eligible and unchanged. It becomes available to normal scoring; any old provisional approval does not carry across the new posting hash. No auto-tailoring authorization is granted. A failed request remains incomplete and can be explicitly retried. Access restrictions pause Dice across search and details for 24 hours. A failed request is not evidence that a vacancy is closed.

No automatic bulk detail harvesting, site scraping, account automation, or application submission. Tests use synthetic responses and no live Dice requests. Full CI and real Windows/Dice acceptance remain pending.
