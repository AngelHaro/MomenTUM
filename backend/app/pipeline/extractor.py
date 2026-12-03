"""Claim extraction pipeline stage (LLM-powered with deterministic heuristic fallback)."""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime
from typing import Literal

from app.clients.llm import LLMClient, LLMError
from app.pipeline.prompts import CLAIM_EXTRACTION_SYSTEM, build_claim_extraction_prompt
from app.schemas import ClaimCategory, ClaimImportance, ExtractedClaim

logger = logging.getLogger(__name__)

_PRICE_RE = re.compile(
    r"(\$\s?\d[\d,]*(?:\.\d{2})?|€\s?\d[\d,]*(?:\.\d{2})?|£\s?\d[\d,]*(?:\.\d{2})?|\d{1,3}%\s*off|save\s+\$?\d+|was\s+\$?\d+|lowest\s+price|limited[- ]time|sale|discount)",
    re.IGNORECASE,
)
_TOS_RE = re.compile(
    r"(refund|money[- ]back|cancel\s+anytime|never\s+sell|privacy|terms\s+of\s+service|data\s+retention|arbitration|warranty|guarantee|no\s+hidden\s+fees|free\s+returns)",
    re.IGNORECASE,
)
_POLITICAL_RE = re.compile(
    r"(senate|congress|parliament|president|minister|election|tax\s+cut|inflation|unemployment|gdp|voted\s+(?:for|against)|legislation|bill\s+passed|government|tariff|climate\s+target)",
    re.IGNORECASE,
)
_METRIC_RE = re.compile(
    r"(\d[\d,\.]*\s*(?:million|billion|thousand|k|m|b|\+)?\s*(?:users|customers|companies|downloads|reviews|teams)|#1\b|fastest|leading|99\.9\d*%)",
    re.IGNORECASE,
)
_FACT_NUM_RE = re.compile(
    r"(\b\d+(?:\.\d+)?%|\b20[12]\d\b|\b19\d\d\b|\b\d[\d,]+\s+(?:people|jobs|deaths|cases|percent|dollars|euros))",
    re.IGNORECASE,
)


def _classify_sentence(sentence: str) -> tuple[ClaimCategory, ClaimImportance, bool, bool] | None:
    if _PRICE_RE.search(sentence):
        return ClaimCategory.PRICE_SALE, ClaimImportance.HIGH, True, True
    if _TOS_RE.search(sentence):
        return ClaimCategory.TERMS_POLICY, ClaimImportance.HIGH, True, True
    if _POLITICAL_RE.search(sentence):
        return ClaimCategory.POLITICAL, ClaimImportance.HIGH, True, True
    if _METRIC_RE.search(sentence):
        return ClaimCategory.PRODUCT_METRIC, ClaimImportance.MEDIUM, True, True
    if _FACT_NUM_RE.search(sentence):
        return ClaimCategory.NEWS_FACT, ClaimImportance.MEDIUM, False, True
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
    # Split on line breaks and sentence boundaries
    raw_chunks = re.split(r"[\n\r]+|(?<=[.!?])\s+", content)
    seen_quotes: set[str] = set()

    for chunk in raw_chunks:
        text = re.sub(r"\s+", " ", chunk).strip(" -*•#\t")
        if len(text) < 22 or len(text) > 260:
            continue
        low = text.lower()
        if low in seen_quotes:
            continue
        classified = _classify_sentence(text)
        if classified is None:
            continue
        category, importance, needs_history, needs_external = classified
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

        candidates.append(
            (
                score,
                ExtractedClaim(
                    id=f"c{len(candidates) + 1}",
                    category=category,
                    quote=text[:240],
                    normalized_claim=f"On {domain}: {text[:220]}",
                    importance=importance,
                    needs_history_check=needs_history,
                    needs_cross_web_check=needs_external,
                    search_queries=queries[:2],
                ),
            )
        )

    candidates.sort(key=lambda pair: pair[0], reverse=True)
    selected = [claim for _, claim in candidates[:max_claims]]
    for idx, claim in enumerate(selected, start=1):
        claim.id = f"c{idx}"
    return selected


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
    """Extract verifiable claims from page content. Returns (claims, optional_warning)."""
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
            max_tokens=2200,
            provider_override=provider_override,
        )
        raw_claims = data.get("claims") or []
        parsed: list[ExtractedClaim] = []
        for idx, item in enumerate(raw_claims[:max_claims], start=1):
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
            parsed.append(
                ExtractedClaim(
                    id=f"c{idx}",
                    category=_safe_category(item.get("category")),
                    quote=(quote or normalized)[:240],
                    normalized_claim=normalized[:320],
                    importance=_safe_importance(item.get("importance")),
                    needs_history_check=bool(item.get("needs_history_check", True)),
                    needs_cross_web_check=bool(item.get("needs_cross_web_check", True)),
                    search_queries=queries,
                )
            )
        if parsed:
            return parsed, None
        return [], (
            "No concrete, objectively verifiable claims (such as specific prices, discounts, stats, "
            "or policy terms) were found in the visible page text. If this is a JS-rendered storefront, "
            "use the LiveVerify Chrome extension or set render_js='always'."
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
