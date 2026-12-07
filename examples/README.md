# Examples

`support-tickets.jsonl` — 60 hand-written customer-support messages, 20 each for billing, technical and account, labelled with a JSON object `{"category": ..., "priority": ...}`.

Use it as **Your data** on the brief, with this brief:

> Classify customer support emails into JSON with "category" (billing, technical or account) and "priority" (low, normal or high).

With 50 or more rows in the confirmed format, curation uses only these rows and makes no web search, so a local run does not depend on Keenable. Make sure the three examples you confirm have the same two keys.
