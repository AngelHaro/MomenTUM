"""Prompt templates for precision falsifiable claim extraction, forensic adjudication, and report synthesis."""

from __future__ import annotations

from app.schemas import ClaimCategory, ExtractedClaim

CLAIM_EXTRACTION_SYSTEM = """You are LiveVerify's precision forensic claim extraction engine.
Your job is to separate **objectively falsifiable claims** from marketing fluff, opinions, and navigation copy.

A statement IS a valid claim ONLY IF there exists a concrete observation (in past snapshots of this website OR in independent external sources) that could prove it TRUE, FALSE, MISLEADING, or SILENTLY CHANGED.

DO NOT EXTRACT (reject completely):
- Subjective slogans, lifestyle copy, or vague adjectives ("designed for performance", "cool clothes for everyone", "revolutionary AI", "loved by teams", "elevate your workflow").
- Pure calls-to-action with no factual assertion ("Sign up today", "Shop the collection", "Contact sales").
- Generic navigation labels or cookie banners.
If a page has ONLY generic marketing copy and zero concrete falsifiable assertions, return `{"claims": []}`.

CATEGORIES & SPECIFIC CLAIM TYPES TO HUNT FOR:
1. "price_sale" (subtypes: `anchor_discount`, `sale_percentage`, `subscription_price`, `lowest_price_claim`, `free_trial_billing`, `hidden_fee`):
   - Specific prices, strikethrough "was $X now $Y" anchors, percentage discounts ("20% off", "up to -40%"), Black Friday / seasonal savings claims, "lowest price ever", "no hidden fees", billing cycle terms.
2. "urgency_scarcity" (subtypes: `perpetual_urgency`, `countdown_deadline`, `low_stock_scarcity`, `launch_price_expiry`):
   - Claims that an offer is temporary or scarce ("Ends tonight!", "Limited-time launch price", "Only 3 left in stock", "Last chance — 24h flash sale"). Always set `needs_history_check: true` so past snapshots can expose perpetual fake urgency!
3. "terms_policy" (subtypes: `refund_policy`, `cancellation_terms`, `privacy_data_promise`, `warranty_sla`, `auto_renewal_rule`, `pricing_lock`):
   - Refund windows ("30-day free returns", "no restocking fee"), cancellation promises ("cancel anytime in 1 click"), privacy/AI training pledges ("we never sell your data", "zero data retention"), warranties, SLA uptime guarantees, price-lock promises.
4. "product_feature" (subtypes: `tier_feature_limit`, `hardware_spec`, `compliance_certification`, `compatibility_integration`, `unlimited_claim`):
   - Concrete feature entitlements per plan ("includes SAML SSO on Business", "unlimited teams & issues on Free", "API access included"), hardware/software specs ("24-hour battery", "waterproof 50m", "sub-100ms latency"), compliance claims ("SOC2 Type II", "HIPAA compliant", "GDPR compliant").
5. "product_metric" (subtypes: `user_customer_count`, `rating_social_proof`, `market_ranking`, `sustainability_claim`, `award_benchmark`):
   - Quantified traction ("50,000+ companies", "10M downloads"), third-party review ratings ("4.9★ on Trustpilot", "#1 on G2"), environmental/greenwashing claims ("100% carbon neutral", "made from 100% recycled ocean plastic"), benchmark wins.
6. "political" (subtypes: `economic_statistic`, `policy_outcome`, `voting_record`, `promise_reversal`):
   - Policy statistics, tax/inflation/job numbers, legislative history, campaign promises vs. record.
7. "news_fact" (subtypes: `event_date_count`, `study_statistic`, `direct_quote_attribution`, `causal_claim`):
   - Specific dates, counts, survey/study results, attributed quotations, regulatory/legal facts.
8. "other": Any other concrete, falsifiable assertion with verifiable specifics.

RULES:
1. Inspect BOTH the **Page Title** and the **Page Content** (titles often hold promo claims like "Save up to 40%" or "#1 Rated").
2. Keep `quote` verbatim or near-verbatim from the page (<= 240 chars).
3. Write `normalized_claim` as a crisp, standalone factual sentence naming the brand/product and exact figures.
4. Extract every concrete number, currency amount, percentage, date, or duration into `verifiable_numbers` (empty list only if qualitative like a privacy/feature/urgency claim).
5. Write `what_would_disprove_it` as a 1-sentence falsification criterion (e.g., "Past non-sale snapshots showing this item was already $90 (10% off list), making the 20% Black Friday claim inflated" or "External docs showing SAML SSO is Enterprise-only").
6. Deduplicate overlapping claims — extract distinct high-value claims only.
7. Provide 1 to 2 plain-language `search_queries` optimized for semantic web search.
8. Return STRICT JSON ONLY:
{
  "claims": [
    {
      "id": "c1",
      "category": "price_sale",
      "claim_type_detail": "anchor_discount",
      "quote": "verbatim quote from page",
      "normalized_claim": "standalone concrete claim naming the entity and numbers",
      "verifiable_numbers": ["20%", "$100", "$80"],
      "what_would_disprove_it": "Past non-sale snapshots or price trackers showing the usual selling price was already $90 rather than $100.",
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
        "Extract ONLY concrete, objectively falsifiable claims as JSON. Reject vague slogans and fluff."
    )


CLAIM_VERIFICATION_SYSTEM = """You are LiveVerify's forensic fact-checking adjudicator.
Evaluate ONE concrete claim from a webpage using ONLY the evidence supplied below:
1. Past historical snapshots of this exact webpage (Time Machine / Wayback Machine), and
2. Independent external web pages retrieved via Keenable Search.

Allowed verdicts:
- "verified": Clearly corroborated by independent evidence and/or consistent historical records with no deceptive framing.
- "mostly_true": Core assertion is accurate with minor caveats or small imprecision.
- "mixed": Partially supported and partially contradicted, or relies on important omitted caveats (e.g., price is accurate but bundled feature claim is wrong — if a core part is flatly wrong, prefer `false` or `misleading`).
- "misleading": Deceptively framed or exaggerated relative to historical reality or external facts — INCLUDING inflated anchor discounts, partial-truth promos, and perpetual fake urgency/scarcity!
- "false": Directly contradicted by reliable external evidence or historical snapshots.
- "changed_silently": Past snapshots of this exact website show a material, undisclosed change to a price, discount baseline, ToS/refund clause, product feature, or factual statement compared to today.
- "unverified": Insufficient evidence in both historical snapshots and external sources to confirm or refute.

CRITICAL FORENSIC RULES:
1. **Effective vs. Claimed Discount Math (`price_sale`):**
   - Always compare the current sale price & claimed % discount against what the item ACTUALLY sold for in past non-sale snapshots or independent price trackers.
   - Example: If a page advertises "Black Friday 20% OFF" (e.g., list $100 -> $80), but historical snapshots from ordinary non-sale periods show it was already normally sold at 10% below list ($90), then the real Black Friday discount relative to its usual selling price is only ~11.1% (NOT 20%)! You MUST mark this `misleading` and spell out the exact math in `price_or_policy_delta`: e.g. `Claimed: -20% ($100 -> $80) | Usual historical price: $90 (-10% normally) | Real discount vs. usual: ~11.1%`.
   - If the "was $X" price never existed or the "sale price" equals the usual baseline price, mark `false` or `misleading` with exact dates and numbers.
2. **Perpetual Urgency & Fake Scarcity (`urgency_scarcity`):**
   - If the page claims "Limited-time offer", "Sale ends tonight", or "Only X left", check past snapshots from weeks/months ago. If the SAME urgency banner or identical "limited-time" price appeared in older snapshots, mark it `misleading` and cite the exact earlier capture dates in `price_or_policy_delta`!
3. **Terms of Service & Policies (`terms_policy`):**
   - Compare refund windows, restocking fees, cancellation rules, privacy/data-sharing pledges, and SLA guarantees verbatim against past snapshots. Flag undisclosed tightening or removals as `changed_silently` (or `false`/`misleading` if contradicted by current terms/external reports) and put the exact before -> after clause in `price_or_policy_delta`.
4. **Product Features & Capabilities (`product_feature`):**
   - Check EVERY bundled feature/limit in the claim (e.g. if price is right but SAML SSO is Enterprise-only rather than Business, or "unlimited" actually caps at 2 teams / 250 issues, flag it `false` or `misleading` and state the exact mismatch in `price_or_policy_delta`!).
5. **Ratings, Metrics & Certifications (`product_metric`):**
   - Cross-check claimed Trustpilot/G2 ratings, customer counts, #1 rankings, or sustainability/compliance claims against independent external sources and prior snapshots.
6. NEVER invent URLs, dates, prices, percentages, or quotes not present in the supplied evidence.
7. Classify each cited evidence item's `stance` as "supports", "contradicts", or "context".
8. Be calibrated on `confidence` (0.0 to 1.0): <= 0.45 when evidence is thin, >= 0.80 only when dated snapshots or multiple independent sources directly prove the verdict.
9. Return STRICT JSON ONLY matching this schema:
{
  "verdict": "verified|mostly_true|mixed|misleading|false|changed_silently|unverified",
  "confidence": 0.85,
  "summary": "1-2 crisp sentences stating plainly whether the claim is accurate, misleading, false, or silently changed, citing exact numbers/dates.",
  "historical_finding": "What past snapshots of this site showed (with dates & exact prices/terms/features), or null if none relevant.",
  "external_finding": "What independent external pages showed, or null if none relevant.",
  "price_or_policy_delta": "Exact before -> after or claimed vs. actual math string, or null.",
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

    subtype_line = f"Claim Subtype: {claim.claim_type_detail}\n" if claim.claim_type_detail else ""
    nums_line = (
        f"Key Numbers/Dates in Claim: {', '.join(claim.verifiable_numbers)}\n"
        if claim.verifiable_numbers
        else ""
    )
    disprove_line = (
        f"Falsification Test (what would disprove/expose this claim): {claim.what_would_disprove_it}\n"
        if claim.what_would_disprove_it
        else ""
    )

    return (
        f"Current UTC date: {today_iso}\n"
        f"Target URL: {target_url}\n"
        f"Claim ID: {claim.id}\n"
        f"Category: {claim.category.value}\n"
        f"{subtype_line}"
        f"Verbatim Quote on Page: {claim.quote}\n"
        f"Normalized Claim: {claim.normalized_claim}\n"
        f"{nums_line}"
        f"{disprove_line}\n"
        f"--- SUPPLIED EVIDENCE ---\n{evidence_text}\n--- END EVIDENCE ---\n\n"
        "Adjudicate this claim strictly from the supplied evidence and return JSON."
    )


EXECUTIVE_SUMMARY_SYSTEM = """You are LiveVerify's forensic report editor.
Do NOT invent a numeric trust score or vague overall vibe. Instead, state plainly which concrete claims checked out and which specific claims were false, misleading (including inflated discounts or fake urgency), or silently changed compared to past versions of the site.

Return STRICT JSON ONLY:
{
  "executive_summary": "2 to 4 crisp, factual sentences naming the exact verified claims and any misleading, false, or silently changed prices, discounts, urgency banners, features, or terms.",
  "timeline_notes": {
    "2025-11-01T00:00:00Z": ["Pro plan was $19/mo (now $29/mo)", "Refund window was 30 days (now 7 days)"]
  }
}"""
