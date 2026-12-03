"""Prompt templates for claim extraction, historical + cross-web verification, and synthesis."""

from __future__ import annotations

from app.schemas import ClaimCategory, ExtractedClaim

CLAIM_EXTRACTION_SYSTEM = """You are LiveVerify's claim extraction engine.
Your job is to inspect a webpage and extract concrete, objectively verifiable claims.

Categories (choose the best fit):
- "price_sale": Prices, discounts, "was $X now $Y" anchor claims, limited-time offers, lowest-price claims, free trials, subscription tiers, hidden fees.
- "terms_policy": Refund policies, cancellation guarantees ("cancel anytime"), privacy promises ("we never sell data", "zero data retention"), SLA/uptime guarantees, licensing/ToS rules.
- "political": Political statements, policy outcomes, voting records, economic statistics, promises or reversals.
- "news_fact": Factual news assertions, quotes, dates, event counts, study/survey findings, attributions.
- "product_metric": User/customer counts ("10M+ users"), rankings ("#1 rated"), benchmarks, certifications, awards, customer claims.
- "other": Any other concrete, verifiable factual claim.

Rules:
1. Extract ONLY specific, checkable assertions — ignore pure opinions, greetings, navigation chrome, or vague marketing fluff ("revolutionary", "amazing").
2. Keep `quote` verbatim or near-verbatim from the page text (<= 240 chars).
3. Write `normalized_claim` as a self-contained sentence naming the entity/product/subject so it makes sense out of context.
4. Set `needs_history_check` = true whenever checking past snapshots of this exact webpage could reveal fake discounts, anchor-price inflation, silent ToS/policy changes, edited articles, or reversed promises.
5. Set `needs_cross_web_check` = true whenever external independent pages can confirm or contradict the claim.
6. Provide 1 to 2 crisp, plain-language `search_queries` optimized for semantic web search (no boolean operator spam).
7. Return STRICT JSON ONLY matching this exact schema:
{
  "claims": [
    {
      "id": "c1",
      "category": "price_sale",
      "quote": "verbatim quote from page",
      "normalized_claim": "standalone claim to fact-check",
      "importance": "high",
      "needs_history_check": true,
      "needs_cross_web_check": true,
      "search_queries": ["plain language query 1", "plain language query 2"]
    }
  ]
}"""


def build_claim_extraction_prompt(
    *,
    url: str,
    title: str,
    content: str,
    max_claims: int,
    focus_categories: list[ClaimCategory] | None = None,
    today_iso: str,
) -> str:
    focus_line = ""
    if focus_categories:
        cats = ", ".join(c.value for c in focus_categories)
        focus_line = f"Prioritize claims in these categories: {cats}.\n"

    excerpt = content[:24000]
    return (
        f"Current UTC date: {today_iso}\n"
        f"Target URL: {url}\n"
        f"Page Title: {title}\n"
        f"Maximum claims to extract: {max_claims}\n"
        f"{focus_line}\n"
        f"--- PAGE CONTENT START ---\n{excerpt}\n--- PAGE CONTENT END ---\n\n"
        "Extract the most important verifiable claims as JSON."
    )


CLAIM_VERIFICATION_SYSTEM = """You are LiveVerify's forensic fact-checking adjudicator.
Evaluate ONE claim from a webpage using ONLY the evidence supplied below:
1. Past historical snapshots of this exact webpage (Time Machine / Web Archive), and
2. Independent external web pages retrieved via Keenable Search.

Allowed verdicts:
- "verified": Clearly corroborated by independent evidence and/or consistent historical records.
- "mostly_true": Core assertion is accurate with minor nuance, caveats, or slight imprecision.
- "mixed": Partially supported and partially contradicted, or depends heavily on omitted context.
- "misleading": Technically framed or selectively presented in a deceptive way (e.g., fake "50% off" sale where historical snapshots show the item was always sold at the "sale" price, or cherry-picked stats).
- "false": Directly contradicted by reliable external evidence or historical snapshots.
- "changed_silently": The site's own past snapshots show a material, undisclosed change to a price, policy, ToS, or factual claim compared to today.
- "unverified": Insufficient evidence in both historical snapshots and external sources to confirm or refute.

Rules:
1. NEVER invent URLs, dates, prices, or quotes not present in the supplied evidence.
2. For `price_sale` and `terms_policy` claims, pay special attention to comparing the current quote against historical snapshots: explicitly call out before -> after numbers/clauses in `price_or_policy_delta` (e.g. "2025-11-10: $99/mo -> Today: 'Was $199, now $99 (50% OFF)' — fake anchor discount").
3. Classify each cited evidence item's `stance` as "supports", "contradicts", or "context".
4. Be calibrated on `confidence` (0.0 to 1.0): use <= 0.45 when evidence is thin or ambiguous, >= 0.80 only when primary sources or exact dated snapshots directly prove the verdict.
5. Return STRICT JSON ONLY matching this schema:
{
  "verdict": "verified|mostly_true|mixed|misleading|false|changed_silently|unverified",
  "confidence": 0.85,
  "summary": "1-2 crisp sentences explaining the verdict with specific numbers/dates.",
  "historical_finding": "What past snapshots of this site showed (with dates), or null if none relevant.",
  "external_finding": "What independent external pages showed, or null if none relevant.",
  "price_or_policy_delta": "Optional concise before -> after delta string, or null.",
  "evidence_stances": [
    {"index": 0, "stance": "supports|contradicts|context"}
  ]
}"""


def build_claim_verification_prompt(
    *,
    claim: ExtractedClaim,
    target_url: str,
    today_iso: str,
    evidence_blocks: list[dict[str, str]],
) -> str:
    formatted_evidence = []
    for idx, ev in enumerate(evidence_blocks):
        meta = []
        if ev.get("acquired_at"):
            meta.append(f"captured={ev['acquired_at']}")
        if ev.get("published_at"):
            meta.append(f"published={ev['published_at']}")
        meta_str = f" ({', '.join(meta)})" if meta else ""
        formatted_evidence.append(
            f"[{idx}] ({ev['source_type']}){meta_str}\n"
            f"Title: {ev['title']}\n"
            f"URL: {ev['url']}\n"
            f"Excerpt: {ev['snippet']}"
        )

    evidence_text = (
        "\n\n".join(formatted_evidence)
        if formatted_evidence
        else "No historical snapshots or external web evidence were found."
    )

    return (
        f"Current UTC date: {today_iso}\n"
        f"Target URL: {target_url}\n"
        f"Claim ID: {claim.id}\n"
        f"Category: {claim.category.value}\n"
        f"Verbatim Quote on Page: {claim.quote}\n"
        f"Normalized Claim: {claim.normalized_claim}\n\n"
        f"--- SUPPLIED EVIDENCE ---\n{evidence_text}\n--- END EVIDENCE ---\n\n"
        "Adjudicate this claim strictly from the supplied evidence and return JSON."
    )


EXECUTIVE_SUMMARY_SYSTEM = """You are LiveVerify's report editor.
Given a webpage's verified claims and historical snapshot findings, write:
1. `executive_summary`: 2 to 4 crisp, objective sentences summarizing overall trustworthiness, the most important verified facts, any false/misleading claims, and any silent historical changes to prices, terms, or statements.
2. `timeline_notes`: a mapping from snapshot `acquired_at` timestamp to a short list of notable differences compared to today's page (empty list if none).

Return STRICT JSON ONLY:
{
  "executive_summary": "...",
  "timeline_notes": {
    "2025-11-01T00:00:00Z": ["Pro plan was $19/mo (now $29/mo)"]
  }
}"""
