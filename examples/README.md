# Examples

`support-tickets.jsonl` — 60 hand-written customer-support messages, 20 each for billing, technical and account, labelled with a JSON object `{"category": ..., "priority": ...}`.

Use it as **Your data** on the brief, with this brief:

> Classify customer support emails into JSON with "category" (billing, technical or account) and "priority" (low, normal or high).

With 50 or more rows in the confirmed format, curation uses only these rows and makes no web search, so a local run does not depend on Keenable. Make sure the three examples you confirm have the same two keys.

`support-tickets-test.jsonl` — 45 further messages (15 per category), none of them in the training file, for measuring a delivered model:

```sh
python scripts/evaluate_model.py --zip customer-support-email-classification-weights.zip
```

It compares the delivered adapter, the same base model without it, and the larger model of `.env` (Ollama's `qwen2.5:7b-instruct` in local mode) on exact JSON match, per-key accuracy and latency, and writes `report/data/evaluation.json`.
