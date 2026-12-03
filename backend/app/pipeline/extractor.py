"""Claim extraction pipeline stage with falsifiability filtering, deduplication, and heuristic fallback."""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime
from difflib import SequenceMatcher
from typing import Literal

from app.clients.llm import LLMClient, LLMError
from app.pipeline.prompts import CLAIM_EXTRACTION_SYSTEM, build_claim_extraction_prompt
from app.schemas import ClaimCategory, ClaimImportance, ExtractedClaim

logger = logging.getLogger(__name__)

_PRICE_RE = re.compile(
    r"(\$\s?\d[\d,]*(?:\.\d{2})?|€\s?\d[\d,]*(?:\.\d{2})?|£\s?\d[\d,]*(?:\.\d{2})?|\d{1,3}%\s*off|save\s+(?:up\s+to\s+)?\$?\d+|was\s+[$€£]?\d+|lowest\s+price)",
    re.IGNORECASE,
)
_URGENCY_RE = re.compile(
    r"(ends\s+(?:tonight|today|soon|in\s+\d+)|only\s+\d+\s+left|limited[- ]time\s+(?:offer|sale|deal|price)|last\s+chance|hurry|flash\s+sale)",
    re.IGNORECASE,
)
_TOS_RE = re.compile(
    r"(refund|money[- ]back|cancel\s+anytime|never\s+sell|zero\s+data\s+retention|privacy\s+policy|terms\s+of\s+service|restocking\s+fee|arbitration|warranty|no\s+hidden\s+fees|free\s+returns)",
    re.IGNORECASE,
)
_FEATURE_RE = re.compile(
    r"(unlimited\s+\w+|includes?\s+(?:saml|sso|api|ai|support)|soc\s?2|hipaa|gdpr|waterproof|\d+\s*(?:hours?|hrs?|gb|tb|mbps|ms)\s+(?:battery|storage|speed|latency))",
    re.IGNORECASE,
)
_POLITICAL_RE = re.compile(
    r"(senate|congress|parliament|president|minister|election|tax\s+cut|inflation|unemployment|gdp|voted\s+(?:for|against)|legislation|bill\s+passed|tariff|climate\s+target)",
    re.IGNORECASE,
)
_METRIC_RE = re.compile(
    r"(\d[\d,\.]*\s*(?:million|billion|thousand|k|m|b|\+)?\s*(?:users|customers|companies|downloads|reviews|teams)|#1\b|99\.9\d*%|\d\.\d\s*(?:stars?|★)|carbon\s+neutral|100%\s+recycled)",
    re.IGNORECASE,
)
_FACT_NUM_RE = re.compile(
    r"(\b\d+(?:\.\d+)?%|\b20[12]\d\b|\b19\d\d\b|\b\d[\d,]+\s+(?:people|jobs|deaths|cases|percent|dollars|euros))",
    re.IGNORECASE,
)
_NUMBER_EXTRACT_RE = re.compile(
    r"(?:[$€£]\s?\d[\d,]*(?:\.\d{1,2})?(?:/\w+)*|\b\d[\d,\.]*\s?(?:%|x|k|m|b|gb|tb|ms|hours?|days?|months?|years?)\b|\b20\d{2}\b)",
    re.IGNORECASE,
)
_PUFFERY_ONLY_RE = re.compile(
    r"^(?:shop|discover|explore|entdecke|experience|elevate|welcome|sign up|get started|learn more)\b",
    re.IGNORECASE,
)


def _extract_numbers(text: str) -> list[str]:
    found = _NUMBER_EXTRACT_RE.findall(text)
    return list(dict.fromkeys(tok.strip() for tok in found if tok.strip()))[:8]


def _classify_sentence(
    sentence: str,
) -> tuple[ClaimCategory, str, ClaimImportance, bool, bool] | None:
    if _URGENCY_RE.search(sentence):
        return ClaimCategory.URGENCY_SCARCITY, "perpetual_urgency", ClaimImportance.HIGH, True, False
    if _PRICE_RE.search(sentence):
        return ClaimCategory.PRICE_SALE, "anchor_discount", ClaimImportance.HIGH, True, True
    if _TOS_RE.search(sentence):
        return ClaimCategory.TERMS_POLICY, "policy_commitment", ClaimImportance.HIGH, True, True
    if _FEATURE_RE.search(sentence):
        return ClaimCategory.PRODUCT_FEATURE, "tier_feature_limit", ClaimImportance.HIGH, True, True
    if _POLITICAL_RE.search(sentence):
        return ClaimCategory.POLITICAL, "political_statement", ClaimImportance.HIGH, True, True
    if _METRIC_RE.search(sentence):
        return ClaimCategory.PRODUCT_METRIC, "social_proof_metric", ClaimImportance.MEDIUM, True, True
    if _FACT_NUM_RE.search(sentence):
        return ClaimCategory.NEWS_FACT, "factual_statistic", ClaimImportance.MEDIUM, False, True
    return None


def heuristic_extract_claims(
    *,
    content: str,
    title: str,
    domain: str,
    max_claims: int,
    focus_categories: list[ClaimCategory] | None = None,
) -> list[ExtractedClaim]:
    """Deterministic claim extractor used when no LLM API key is configured or LLM fails."""
    candidates: list[tuple[int, ExtractedClaim]] = []
    combined_text = f"{title}\n{content}" if title else content
    raw_chunks = re.split(r"[\n\r]+|(?<=[.!?])\s+", combined_text)
    seen_quotes: set[str] = set()

    for chunk in raw_chunks:
        text = re.sub(r"\s+", " ", chunk).strip(" -*•#\t")
        if len(text) < 18 or len(text) > 260:
            continue
        low = text.lower()
        if low in seen_quotes:
            continue
        classified = _classify_sentence(text)
        if classified is None:
            continue
        category, subtype, importance, needs_history, needs_external = classified
        if focus_categories and category not in focus_categories:
            continue
        seen_quotes.add(low)

        score = 3 if importance == ClaimImportance.HIGH else 2
        if focus_categories and category in focus_categories:
            score += 2

        subject = title.split("|")[0].split("-")[0].strip() if title else domain
        query_base = re.sub(r"[^\w\s$€£%.-]", " ", text)
        query_base = re.sub(r"\s+", " ", query_base).strip()[:120]
        queries = [f"{subject} {query_base}".strip()[:160]]
        if category == ClaimCategory.PRICE_SALE:
            queries.append(f"{subject} price history discount review")
        elif category == ClaimCategory.TERMS_POLICY:
            queries.append(f"{domain} terms of service refund privacy policy changes")
        elif category == ClaimCategory.PRODUCT_FEATURE:
            queries.append(f"{subject} plan features limits documentation review")

        candidates.append(
            (
                score,
                ExtractedClaim(
                    id=f"c{len(candidates) + 1}",
                    category=category,
                    claim_type_detail=subtype,
                    quote=text[:240],
                    normalized_claim=f"On {domain}: {text[:220]}",
                    verifiable_numbers=_extract_numbers(text),
                    what_would_disprove_it=(
                        f"Past snapshots of {domain} or independent sources contradicting '{text[:120]}'."
                    ),
                    importance=importance,
                    needs_history_check=needs_history,
                    needs_cross_web_check=needs_external,
                    search_queries=queries[:2],
                ),
            )
        )

    candidates.sort(key=lambda pair: pair[0], reverse=True)
    selected = [claim for _, claim in candidates[:max_claims]]
    return _clean_and_deduplicate_claims(selected, max_claims=max_claims)


def _is_concrete_falsifiable(claim: ExtractedClaim) -> bool:
    """Reject vague marketing slogans that snuck through without any falsifiable substance."""
    quote = claim.quote.strip()
    norm = claim.normalized_claim.strip()
    if len(quote) < 10 and len(norm) < 12:
        return False
    has_signal = bool(
        claim.verifiable_numbers
        or _PRICE_RE.search(quote)
        or _URGENCY_RE.search(quote)
        or _TOS_RE.search(quote)
        or _FEATURE_RE.search(quote)
        or _METRIC_RE.search(quote)
        or _POLITICAL_RE.search(quote)
        or _FACT_NUM_RE.search(quote)
        or (claim.what_would_disprove_it and len(claim.what_would_disprove_it.strip()) >= 18)
    )
    if not has_signal and _PUFFERY_ONLY_RE.search(quote):
        return False
    return has_signal


def _clean_and_deduplicate_claims(
    claims: list[ExtractedClaim],
    *,
    max_claims: int,
) -> list[ExtractedClaim]:
    """Filter non-falsifiable puffery and merge near-duplicate extracted claims."""
    kept: list[ExtractedClaim] = []
    for claim in claims:
        if not _is_concrete_falsifiable(claim):
            continue
        norm_key = re.sub(r"\W+", " ", claim.normalized_claim.lower()).strip()
        quote_key = re.sub(r"\W+", " ", claim.quote.lower()).strip()

        is_dup = False
        for existing in kept:
            ex_norm = re.sub(r"\W+", " ", existing.normalized_claim.lower()).strip()
            ex_quote = re.sub(r"\W+", " ", existing.quote.lower()).strip()
            if (
                quote_key == ex_quote
                or norm_key == ex_norm
                or SequenceMatcher(None, norm_key, ex_norm).ratio() >= 0.82
            ):
                is_dup = True
                break
        if not is_dup:
            kept.append(claim)
        if len(kept) >= max_claims:
            break

    for idx, claim in enumerate(kept, start=1):
        claim.id = f"c{idx}"
    return kept


def _safe_category(raw: str | None) -> ClaimCategory:
    if not raw:
        return ClaimCategory.OTHER
    try:
        return ClaimCategory(raw.strip().lower())
    except ValueError:
        return ClaimCategory.OTHER


def _safe_importance(raw: str | None) -> ClaimImportance:
    if not raw:
        return ClaimImportance.MEDIUM
    try:
        return ClaimImportance(raw.strip().lower())
    except ValueError:
        return ClaimImportance.MEDIUM


async def extract_claims(
    *,
    llm: LLMClient,
    url: str,
    domain: str,
    title: str,
    content: str,
    max_claims: int,
    focus_categories: list[ClaimCategory] | None = None,
    provider_override: Literal["auto", "anthropic", "verda", "heuristic"] | None = None,
) -> tuple[list[ExtractedClaim], str | None]:
    """Extract concrete, falsifiable claims from page content. Returns (claims, optional_warning)."""
    provider = llm.resolve_provider(provider_override)
    if provider == "heuristic":
        claims = heuristic_extract_claims(
            content=content,
            title=title,
            domain=domain,
            max_claims=max_claims,
            focus_categories=focus_categories,
        )
        return claims, "Running in heuristic mode (no ANTHROPIC_API_KEY or VERDA_INFERENCE_API_KEY configured)."

    today_iso = datetime.now(UTC).strftime("%Y-%m-%d")
    user_prompt = build_claim_extraction_prompt(
        url=url,
        title=title,
        content=content,
        max_claims=max_claims,
        focus_categories=focus_categories,
        today_iso=today_iso,
    )

    try:
        data = await llm.complete_json(
            system_prompt=CLAIM_EXTRACTION_SYSTEM,
            user_prompt=user_prompt,
            tier="fast",
            max_tokens=2600,
            provider_override=provider_override,
        )
        raw_claims = data.get("claims") or []
        parsed: list[ExtractedClaim] = []
        for idx, item in enumerate(raw_claims[: max_claims + 4], start=1):
            if not isinstance(item, dict):
                continue
            quote = str(item.get("quote") or "").strip()
            normalized = str(item.get("normalized_claim") or quote).strip()
            if not quote and not normalized:
                continue
            queries = [
                str(q).strip()
                for q in (item.get("search_queries") or [])
                if isinstance(q, str) and q.strip()
            ][:2]
            if not queries:
                queries = [normalized[:140]]
            raw_nums = item.get("verifiable_numbers") or []
            nums = [str(n).strip() for n in raw_nums if str(n).strip()][:8]
            if not nums:
                nums = _extract_numbers(f"{quote} {normalized}")
            parsed.append(
                ExtractedClaim(
                    id=f"c{idx}",
                    category=_safe_category(item.get("category")),
                    claim_type_detail=(
                        str(item["claim_type_detail"]).strip()[:60]
                        if item.get("claim_type_detail")
                        else None
                    ),
                    quote=(quote or normalized)[:240],
                    normalized_claim=normalized[:320],
                    verifiable_numbers=nums,
                    what_would_disprove_it=(
                        str(item["what_would_disprove_it"]).strip()[:280]
                        if item.get("what_would_disprove_it")
                        else None
                    ),
                    importance=_safe_importance(item.get("importance")),
                    needs_history_check=bool(item.get("needs_history_check", True)),
                    needs_cross_web_check=bool(item.get("needs_cross_web_check", True)),
                    search_queries=queries,
                )
            )
        cleaned = _clean_and_deduplicate_claims(parsed, max_claims=max_claims)
        if cleaned:
            return cleaned, None
        return [], (
            "No concrete, objectively falsifiable claims (such as specific prices, discounts, "
            "urgency deadlines, product specs, or policy terms) were found in the visible page text. "
            "If this is a JS-rendered storefront, use the LiveVerify Chrome extension or set render_js='always'."
        )
    except LLMError as exc:
        logger.warning("LLM claim extraction failed, falling back to heuristic extractor: %s", exc)
        fallback = heuristic_extract_claims(
            content=content,
            title=title,
            domain=domain,
            max_claims=max_claims,
            focus_categories=focus_categories,
        )
        return fallback, f"LLM extraction failed ({exc}); used heuristic fallback."
