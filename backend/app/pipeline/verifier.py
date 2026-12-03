"""Core 5-stage async LiveVerify pipeline supporting both REST and live SSE streaming."""

from __future__ import annotations

import asyncio
import logging
import re
import time
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any, Literal

from app.clients.browser import render_page_with_headless_browser
from app.clients.creem import CreemClient, CreemError
from app.clients.keenable import (
    FetchedPage,
    KeenableClient,
    KeenableError,
    SearchResult,
    normalize_domain,
    strip_html_to_text,
)
from app.clients.llm import LLMClient, LLMError
from app.config import Settings
from app.pipeline.extractor import extract_claims
from app.pipeline.history import (
    HistoricalContext,
    HistoricalSnapshot,
    extract_relevant_excerpt,
    fetch_historical_context,
)
from app.pipeline.prompts import (
    CLAIM_VERIFICATION_SYSTEM,
    EXECUTIVE_SUMMARY_SYSTEM,
    build_claim_verification_prompt,
)
from app.pipeline.report import (
    build_fallback_executive_summary,
    compute_counts,
    sort_claims_flagged_first,
    summarize_claim_audit,
)
from app.schemas import (
    ClaimCategory,
    ClaimImportance,
    ClaimVerificationResult,
    EvidenceItem,
    EvidenceStance,
    ExtractedClaim,
    HistoricalSnapshotSummary,
    HistoryProvider,
    PipelineMetrics,
    Verdict,
    VerificationReport,
    VerifyPageRequest,
    VerifySingleClaimRequest,
)
from app.storage import ReportStore

logger = logging.getLogger(__name__)


def _ms_since(start: float) -> int:
    return max(0, int((time.perf_counter() - start) * 1000))


def _safe_verdict(raw: str | None) -> Verdict:
    if not raw:
        return Verdict.UNVERIFIED
    try:
        return Verdict(raw.strip().lower())
    except ValueError:
        return Verdict.UNVERIFIED


def _safe_stance(raw: str | None) -> EvidenceStance:
    if not raw:
        return EvidenceStance.CONTEXT
    try:
        return EvidenceStance(raw.strip().lower())
    except ValueError:
        return EvidenceStance.CONTEXT


def _heuristic_verdict(
    claim: ExtractedClaim,
    evidence: list[EvidenceItem],
    snapshots: list[HistoricalSnapshot],
) -> ClaimVerificationResult:
    """Deterministic fallback adjudicator when no LLM API key is configured."""
    hist_items = [e for e in evidence if e.source_type == "historical_snapshot"]
    ext_items = [e for e in evidence if e.source_type == "external_web"]

    price_delta: str | None = None
    verdict = Verdict.UNVERIFIED
    confidence = 0.35
    hist_finding: str | None = None
    ext_finding: str | None = None

    # Simple price comparison between current quote and historical excerpts
    curr_prices = re.findall(r"[$€£]\s?\d[\d,]*(?:\.\d{2})?", claim.quote)
    if curr_prices and hist_items:
        past_prices = re.findall(r"[$€£]\s?\d[\d,]*(?:\.\d{2})?", " ".join(e.snippet for e in hist_items))
        if past_prices:
            hist_finding = (
                f"Historical snapshot(s) referenced prices {sorted(set(past_prices))[:4]} "
                f"compared to current page prices {sorted(set(curr_prices))[:4]}."
            )
            if set(curr_prices) != set(past_prices):
                price_delta = f"Historical {past_prices[0]} -> Current {curr_prices[0]}"
                verdict = Verdict.CHANGED_SILENTLY
                confidence = 0.55
            elif re.search(r"%\s*off|was\s+[$€£]|sale|discount", claim.quote, re.IGNORECASE):
                price_delta = f"Historical {past_prices[0]} == Current 'sale' {curr_prices[0]}"
                verdict = Verdict.MISLEADING
                confidence = 0.58
            else:
                verdict = Verdict.VERIFIED
                confidence = 0.55
    elif hist_items:
        hist_finding = f"Found {len(hist_items)} historical snapshot excerpt(s) for comparison."

    if ext_items:
        ext_finding = f"Retrieved {len(ext_items)} independent external web source(s) via Keenable Search."
        if verdict == Verdict.UNVERIFIED:
            # Look for obvious debunking words in external snippets
            combined = " ".join(e.snippet.lower() for e in ext_items)
            if any(w in combined for w in ("false", "debunked", "misleading", "scam", "fake discount")):
                verdict = Verdict.MIXED
                confidence = 0.5
            else:
                verdict = Verdict.MOSTLY_TRUE if len(ext_items) >= 2 else Verdict.UNVERIFIED
                confidence = 0.45

    summary = (
        f"Heuristic check ({len(hist_items)} historical snapshot(s), {len(ext_items)} external source(s)): "
        f"{hist_finding or ext_finding or 'Configure ANTHROPIC_API_KEY or VERDA_INFERENCE_API_KEY for full AI adjudication.'}"
    )

    return ClaimVerificationResult(
        claim=claim,
        verdict=verdict,
        confidence=confidence,
        summary=summary,
        historical_finding=hist_finding,
        external_finding=ext_finding,
        price_or_policy_delta=price_delta,
        evidence=evidence,
    )


class LiveVerifyPipeline:
    """Orchestrates live page ingestion, claim extraction, Time Machine history, and parallel fact-checking."""

    def __init__(
        self,
        *,
        settings: Settings,
        keenable: KeenableClient,
        llm: LLMClient,
        creem: CreemClient,
        store: ReportStore,
    ) -> None:
        self._settings = settings
        self._keenable = keenable
        self._llm = llm
        self._creem = creem
        self._store = store

    # ------------------------------------------------------------------
    # Stage 1: Current page ingestion
    # ------------------------------------------------------------------

    async def _ingest_page(
        self,
        req: VerifyPageRequest,
        session_id: str,
    ) -> tuple[FetchedPage, int, list[str]]:
        warnings: list[str] = []
        fetch_calls = 0

        if req.raw_content and req.raw_content.strip():
            raw = req.raw_content.strip()
            if "<html" in raw[:500].lower() or "</p>" in raw[:2000].lower():
                parsed_title, cleaned = strip_html_to_text(raw)
            else:
                parsed_title, cleaned = "", raw
            page = FetchedPage(
                url=req.url,
                title=req.page_title or parsed_title or (normalize_domain(req.url) or req.url),
                content=cleaned[: self._settings.max_page_chars],
                total_chars=len(cleaned),
                truncated=len(cleaned) > self._settings.max_page_chars,
            )
            return page, fetch_calls, warnings

        if req.render_js == "always":
            rendered = await render_page_with_headless_browser(
                req.url, max_chars=self._settings.max_page_chars
            )
            if rendered and rendered.ok:
                warnings.append("Rendered live DOM via headless browser (render_js='always').")
                return rendered, fetch_calls, warnings

        # Primary: Keenable Fetch (live read preferred, fallback to indexed copy, fallback to headless/direct HTTP)
        fetched_page: FetchedPage | None = None
        try:
            fetch_calls += 1
            pages = await self._keenable.fetch(
                [req.url],
                max_chars=self._settings.max_page_chars,
                links=20,
                max_age_hours=0,
                session_id=session_id,
            )
            if pages and pages[0].ok:
                fetched_page = pages[0]
            elif pages and pages[0].error_code:
                warnings.append(
                    f"Keenable live fetch returned {pages[0].error_code}; trying stored index / direct fetch."
                )
        except KeenableError as exc:
            warnings.append(f"Keenable live fetch failed ({exc}); trying fallback.")

        if fetched_page is None:
            # Try Keenable indexed copy without forcing max_age_hours=0
            try:
                fetch_calls += 1
                pages = await self._keenable.fetch(
                    [req.url],
                    max_chars=self._settings.max_page_chars,
                    session_id=session_id,
                )
                if pages and pages[0].ok:
                    fetched_page = pages[0]
            except KeenableError:
                pass

        # Auto JS-rendering upgrade for sparse JS-rendered storefronts (e.g. Nike/SPAs without prices in static HTML)
        if req.render_js == "auto" and (
            fetched_page is None
            or (
                len(fetched_page.content) < 4000
                and not re.search(r"([$€£]\s?\d|\d+\s?%)", fetched_page.content)
            )
        ):
            rendered = await render_page_with_headless_browser(
                req.url, max_chars=self._settings.max_page_chars
            )
            if rendered and rendered.ok and (
                fetched_page is None or len(rendered.content) > len(fetched_page.content) * 1.25
            ):
                warnings.append(
                    "Upgraded to headless browser DOM capture because static fetch returned sparse JS-rendered content."
                )
                return rendered, fetch_calls, warnings

        if fetched_page is not None:
            return fetched_page, fetch_calls, warnings

        # Final fallback: direct HTTP GET
        direct = await self._keenable.direct_fetch_fallback(
            req.url, max_chars=self._settings.max_page_chars
        )
        if direct.ok:
            warnings.append("Used direct HTTP fetch fallback because Keenable Fetch could not read the page.")
            return direct, fetch_calls, warnings

        raise RuntimeError(
            f"Could not fetch webpage content from {req.url}: {direct.error_message or 'unknown error'}"
        )

    # ------------------------------------------------------------------
    # Stage 4: Single-claim fact-checking (Historical + Cross-Web)
    # ------------------------------------------------------------------

    async def _verify_one_claim(
        self,
        *,
        claim: ExtractedClaim,
        target_url: str,
        target_domain: str | None,
        snapshots: list[HistoricalSnapshot],
        check_external_web: bool,
        search_mode: Literal["realtime", "pro"],
        provider_override: Literal["auto", "anthropic", "verda", "heuristic"] | None,
        session_id: str,
    ) -> tuple[ClaimVerificationResult, int]:
        t0 = time.perf_counter()
        search_calls = 0
        evidence: list[EvidenceItem] = []

        # A. Past instances of this specific website
        if claim.needs_history_check and snapshots:
            for snap in snapshots:
                excerpt = extract_relevant_excerpt(
                    snap.content,
                    claim,
                    snapshot_title=snap.title,
                    max_chars=1500,
                )
                if excerpt.strip():
                    evidence.append(
                        EvidenceItem(
                            source_type="historical_snapshot",
                            title=snap.title or f"Historical snapshot of {target_domain or target_url}",
                            url=snap.url,
                            snippet=excerpt,
                            acquired_at=snap.acquired_at,
                            stance=EvidenceStance.CONTEXT,
                        )
                    )

        # B. Independent external pages via Keenable Search
        if check_external_web and claim.needs_cross_web_check:
            queries = claim.search_queries[:2] or [claim.normalized_claim[:150]]
            exclude = [target_domain] if target_domain else None

            search_tasks = [
                self._keenable.search(
                    q,
                    mode=search_mode,
                    exclude_domains=exclude,
                    max_results=4,
                    snippet_max_length=1200,
                    objective=f"Fact-check this {claim.category.value} claim with independent authoritative sources: {claim.normalized_claim[:300]}",
                    session_id=session_id,
                )
                for q in queries
            ]
            search_calls += len(search_tasks)
            batches = await asyncio.gather(*search_tasks, return_exceptions=True)

            seen_urls: set[str] = set()
            for batch in batches:
                if isinstance(batch, Exception):
                    logger.debug("Keenable search error for claim %s: %s", claim.id, batch)
                    continue
                for res in batch:
                    assert isinstance(res, SearchResult)
                    if not res.url or res.url in seen_urls or not res.snippet.strip():
                        continue
                    seen_urls.add(res.url)
                    evidence.append(
                        EvidenceItem(
                            source_type="external_web",
                            title=res.title,
                            url=res.url,
                            snippet=res.snippet[:1200],
                            published_at=res.published_at,
                            acquired_at=res.acquired_at,
                            stance=EvidenceStance.CONTEXT,
                        )
                    )
                    if len([e for e in evidence if e.source_type == "external_web"]) >= 6:
                        break

        # C. Adjudicate with LLM (or heuristic fallback)
        provider = self._llm.resolve_provider(provider_override)
        if provider == "heuristic":
            result = _heuristic_verdict(claim, evidence, snapshots)
            result.latency_ms = _ms_since(t0)
            return result, search_calls

        evidence_blocks = [
            {
                "source_type": e.source_type,
                "title": e.title,
                "url": e.url,
                "snippet": e.snippet,
                "published_at": e.published_at or "",
                "acquired_at": e.acquired_at or "",
            }
            for e in evidence
        ]
        today_iso = datetime.now(UTC).strftime("%Y-%m-%d")
        user_prompt = build_claim_verification_prompt(
            claim=claim,
            target_url=target_url,
            today_iso=today_iso,
            evidence_blocks=evidence_blocks,
        )

        try:
            verdict_json = await self._llm.complete_json(
                system_prompt=CLAIM_VERIFICATION_SYSTEM,
                user_prompt=user_prompt,
                tier="fast",
                max_tokens=1100,
                provider_override=provider_override,
            )
            # Apply LLM stances back onto cited evidence items
            for stance_entry in verdict_json.get("evidence_stances") or []:
                if not isinstance(stance_entry, dict):
                    continue
                idx = stance_entry.get("index")
                if isinstance(idx, int) and 0 <= idx < len(evidence):
                    evidence[idx].stance = _safe_stance(stance_entry.get("stance"))

            raw_conf = verdict_json.get("confidence", 0.5)
            try:
                confidence = max(0.0, min(1.0, float(raw_conf)))
            except (TypeError, ValueError):
                confidence = 0.5

            result = ClaimVerificationResult(
                claim=claim,
                verdict=_safe_verdict(verdict_json.get("verdict")),
                confidence=confidence,
                summary=str(verdict_json.get("summary") or "No summary generated.").strip(),
                historical_finding=(
                    str(verdict_json["historical_finding"]).strip()
                    if verdict_json.get("historical_finding")
                    else None
                ),
                external_finding=(
                    str(verdict_json["external_finding"]).strip()
                    if verdict_json.get("external_finding")
                    else None
                ),
                price_or_policy_delta=(
                    str(verdict_json["price_or_policy_delta"]).strip()
                    if verdict_json.get("price_or_policy_delta")
                    else None
                ),
                evidence=evidence,
                latency_ms=_ms_since(t0),
            )
            return result, search_calls
        except LLMError as exc:
            logger.warning("LLM adjudication failed for claim %s: %s", claim.id, exc)
            result = _heuristic_verdict(claim, evidence, snapshots)
            result.latency_ms = _ms_since(t0)
            return result, search_calls

    # ------------------------------------------------------------------
    # Stage 5: Executive summary synthesis
    # ------------------------------------------------------------------

    async def _synthesize_executive_summary(
        self,
        *,
        domain: str,
        url: str,
        status_headline: str,
        claims: list[ClaimVerificationResult],
        snapshots: list[HistoricalSnapshot],
        provider_override: Literal["auto", "anthropic", "verda", "heuristic"] | None,
    ) -> tuple[str, dict[str, list[str]]]:
        provider = self._llm.resolve_provider(provider_override)
        if provider == "heuristic" or not claims:
            return (
                build_fallback_executive_summary(
                    domain=domain,
                    status_headline=status_headline,
                    claims=claims,
                    snapshot_count=len(snapshots),
                ),
                {},
            )

        claim_lines = []
        for c in claims:
            delta = f" | Delta: {c.price_or_policy_delta}" if c.price_or_policy_delta else ""
            hist = f" | History: {c.historical_finding}" if c.historical_finding else ""
            claim_lines.append(
                f"- [{c.claim.id}] ({c.claim.category.value}) {c.verdict.value.upper()} ({int(c.confidence*100)}%): "
                f"{c.claim.normalized_claim} -> {c.summary}{delta}{hist}"
            )
        snap_dates = [s.acquired_at for s in snapshots]
        prompt = (
            f"URL: {url}\nDomain: {domain}\nAudit Result: {status_headline}\n"
            f"Historical snapshot dates inspected: {snap_dates}\n\n"
            f"Audited Claims:\n" + "\n".join(claim_lines)
        )
        try:
            data = await self._llm.complete_json(
                system_prompt=EXECUTIVE_SUMMARY_SYSTEM,
                user_prompt=prompt,
                tier="strong",
                max_tokens=700,
                provider_override=provider_override,
            )
            summary = str(data.get("executive_summary") or "").strip()
            notes_raw = data.get("timeline_notes") or {}
            timeline_notes: dict[str, list[str]] = {}
            if isinstance(notes_raw, dict):
                for k, v in notes_raw.items():
                    if isinstance(v, list):
                        timeline_notes[str(k)] = [str(item) for item in v if item]
            if summary:
                return summary, timeline_notes
        except LLMError as exc:
            logger.debug("Executive summary LLM synthesis skipped: %s", exc)

        return (
            build_fallback_executive_summary(
                domain=domain,
                status_headline=status_headline,
                claims=claims,
                snapshot_count=len(snapshots),
            ),
            {},
        )

    # ------------------------------------------------------------------
    # Public Streaming & Batch Orchestrators
    # ------------------------------------------------------------------

    async def verify_page_stream(
        self, req: VerifyPageRequest
    ) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        """Run full LiveVerify pipeline, yielding (event_name, payload) tuples for SSE."""
        pipeline_t0 = time.perf_counter()
        report_id = f"lv_{uuid.uuid4().hex[:12]}"
        domain = normalize_domain(req.url) or req.url
        metrics = PipelineMetrics()
        provider_name, model_name = self._llm.resolve_model(
            tier="fast", override=req.llm_provider
        )
        metrics.llm_provider = provider_name
        metrics.llm_model = model_name
        warnings: list[str] = []

        # Optional CREEM credit metering
        if self._creem.enabled and req.creem_credit_account_id:
            try:
                await self._creem.debit_account(
                    account_id=req.creem_credit_account_id,
                    amount=self._settings.creem_credits_per_verify,
                    reference=report_id,
                    idempotency_key=f"verify_{report_id}",
                )
                metrics.creem_credits_charged = self._settings.creem_credits_per_verify
            except CreemError as exc:
                yield ("error", {"report_id": report_id, "code": "creem_billing_error", "message": str(exc)})
                return

        yield (
            "started",
            {
                "report_id": report_id,
                "url": req.url,
                "domain": domain,
                "llm_provider": provider_name,
                "llm_model": model_name,
            },
        )

        # Stage 1: Fetch live webpage
        fetch_t0 = time.perf_counter()
        try:
            page, fetch_calls, fetch_warnings = await self._ingest_page(req, session_id=report_id)
        except Exception as exc:
            yield ("error", {"report_id": report_id, "code": "page_fetch_failed", "message": str(exc)})
            return

        metrics.fetch_ms = _ms_since(fetch_t0)
        metrics.keenable_fetch_calls += fetch_calls
        warnings.extend(fetch_warnings)

        page_title = page.title or domain
        yield (
            "page_fetched",
            {
                "report_id": report_id,
                "url": page.url or req.url,
                "title": page_title,
                "total_chars": page.total_chars,
                "fetch_ms": metrics.fetch_ms,
            },
        )

        # Stage 2 & Stage 3 IN PARALLEL: extract claims + fetch historical snapshots of this URL
        extract_t0 = time.perf_counter()
        history_t0 = time.perf_counter()

        async def _run_extraction() -> tuple[list[ExtractedClaim], str | None, int]:
            claims_out, warn = await extract_claims(
                llm=self._llm,
                url=page.url or req.url,
                domain=domain,
                title=page_title,
                content=page.content,
                max_claims=req.max_claims,
                focus_categories=req.focus_categories,
                provider_override=req.llm_provider,
            )
            return claims_out, warn, _ms_since(extract_t0)

        async def _run_history() -> tuple[HistoricalContext, int]:
            if not req.check_history:
                return HistoricalContext(provider=HistoryProvider.NONE), 0
            hctx = await fetch_historical_context(
                keenable=self._keenable,
                url=page.url or req.url,
                domain=domain,
                history_months=req.history_months,
                max_snapshots=req.max_snapshots,
                enable_wayback_fallback=self._settings.enable_wayback_fallback,
                session_id=report_id,
            )
            return hctx, _ms_since(history_t0)

        (extracted_claims, extract_warning, extract_ms), (hist_ctx, hist_ms) = await asyncio.gather(
            _run_extraction(), _run_history()
        )

        metrics.extraction_ms = extract_ms
        metrics.history_ms = hist_ms
        metrics.history_provider = hist_ctx.provider
        metrics.keenable_time_machine_calls += hist_ctx.time_machine_calls
        metrics.keenable_search_calls += hist_ctx.search_calls
        if extract_warning:
            warnings.append(extract_warning)
        warnings.extend(hist_ctx.warnings)

        yield (
            "claims_extracted",
            {
                "report_id": report_id,
                "count": len(extracted_claims),
                "extraction_ms": metrics.extraction_ms,
                "claims": [c.model_dump() for c in extracted_claims],
            },
        )

        yield (
            "history_loaded",
            {
                "report_id": report_id,
                "provider": hist_ctx.provider.value,
                "snapshot_count": len(hist_ctx.snapshots),
                "history_ms": metrics.history_ms,
                "snapshots": [
                    {"acquired_at": s.acquired_at, "url": s.url, "title": s.title}
                    for s in hist_ctx.snapshots
                ],
            },
        )

        # Stage 4: Parallel per-claim verification with live streaming as each finishes
        verify_t0 = time.perf_counter()
        semaphore = asyncio.Semaphore(self._settings.max_concurrent_claim_checks)
        claim_results_by_id: dict[str, ClaimVerificationResult] = {}

        async def _bounded_verify(c: ExtractedClaim) -> tuple[ClaimVerificationResult, int]:
            async with semaphore:
                return await self._verify_one_claim(
                    claim=c,
                    target_url=page.url or req.url,
                    target_domain=domain,
                    snapshots=hist_ctx.snapshots,
                    check_external_web=req.check_external_web,
                    search_mode=req.search_mode,
                    provider_override=req.llm_provider,
                    session_id=report_id,
                )

        tasks = [asyncio.create_task(_bounded_verify(c)) for c in extracted_claims]
        for done_task in asyncio.as_completed(tasks):
            result, s_calls = await done_task
            metrics.keenable_search_calls += s_calls
            claim_results_by_id[result.claim.id] = result
            yield ("claim_verified", result.model_dump())

        metrics.verification_ms = _ms_since(verify_t0)
        ordered_results = [
            claim_results_by_id[c.id]
            for c in extracted_claims
            if c.id in claim_results_by_id
        ]

        # Stage 5: Build & persist final report (flagged claims surfaced first)
        ordered_results = sort_claims_flagged_first(ordered_results)
        (
            overall_status,
            status_headline,
            verified_count,
            flagged_count,
            silent_change_count,
        ) = summarize_claim_audit(ordered_results)
        verdict_counts, category_counts = compute_counts(ordered_results)
        exec_summary, timeline_notes = await self._synthesize_executive_summary(
            domain=domain,
            url=page.url or req.url,
            status_headline=status_headline,
            claims=ordered_results,
            snapshots=hist_ctx.snapshots,
            provider_override=req.llm_provider,
        )

        timeline: list[HistoricalSnapshotSummary] = []
        for s in hist_ctx.snapshots:
            notes = list(timeline_notes.get(s.acquired_at, []))
            snap_title = (s.title or "").strip()
            curr_title = (page_title or "").strip()
            if (
                snap_title
                and curr_title
                and snap_title.lower() != curr_title.lower()
                and not any("title" in n.lower() for n in notes)
            ):
                notes.insert(0, f"Title differed: '{snap_title}' -> now '{curr_title}'")
            timeline.append(
                HistoricalSnapshotSummary(
                    acquired_at=s.acquired_at,
                    url=s.url,
                    title=s.title,
                    provider=s.provider,
                    total_chars=s.total_chars,
                    excerpt=s.content[:300].strip(),
                    notable_changes=notes,
                )
            )

        metrics.total_latency_ms = _ms_since(pipeline_t0)
        report = VerificationReport(
            report_id=report_id,
            url=page.url or req.url,
            domain=domain,
            page_title=page_title,
            checked_at=datetime.now(UTC),
            overall_status=overall_status,
            status_headline=status_headline,
            verified_count=verified_count,
            flagged_count=flagged_count,
            silent_change_count=silent_change_count,
            executive_summary=exec_summary,
            verdict_counts=verdict_counts,
            category_counts=category_counts,
            historical_timeline=timeline,
            claims=ordered_results,
            warnings=warnings,
            metrics=metrics,
        )

        await self._store.save(report)
        yield ("report_complete", report.model_dump(mode="json"))

    async def verify_page(self, req: VerifyPageRequest) -> VerificationReport:
        """Run the full pipeline synchronously and return the final VerificationReport."""
        final_report: dict[str, Any] | None = None
        last_error: str | None = None

        async for event_name, payload in self.verify_page_stream(req):
            if event_name == "error":
                last_error = payload.get("message", "Verification failed")
            elif event_name == "report_complete":
                final_report = payload

        if final_report is None:
            raise RuntimeError(last_error or "Verification pipeline finished without producing a report.")

        return VerificationReport.model_validate(final_report)

    async def verify_single_claim(
        self, req: VerifySingleClaimRequest
    ) -> ClaimVerificationResult:
        """Fast single-claim verification (for browser selection or live stream checking)."""
        session_id = f"lvc_{uuid.uuid4().hex[:10]}"
        domain = normalize_domain(req.source_url) if req.source_url else None
        claim = ExtractedClaim(
            id="c1",
            category=req.category or ClaimCategory.OTHER,
            quote=req.claim[:240],
            normalized_claim=req.claim[:320],
            importance=ClaimImportance.HIGH,
            needs_history_check=bool(req.check_history and req.source_url),
            needs_cross_web_check=True,
            search_queries=[req.claim[:160]],
        )

        snapshots: list[HistoricalSnapshot] = []
        if req.check_history and req.source_url and domain:
            hist_ctx = await fetch_historical_context(
                keenable=self._keenable,
                url=req.source_url,
                domain=domain,
                history_months=req.history_months,
                max_snapshots=2,
                enable_wayback_fallback=self._settings.enable_wayback_fallback,
                session_id=session_id,
            )
            snapshots = hist_ctx.snapshots

        result, _ = await self._verify_one_claim(
            claim=claim,
            target_url=req.source_url or "",
            target_domain=domain,
            snapshots=snapshots,
            check_external_web=True,
            search_mode=req.search_mode,
            provider_override=req.llm_provider,
            session_id=session_id,
        )
        return result
