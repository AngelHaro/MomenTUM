"""Historical website snapshot retrieval (Keenable Time Machine + Wayback/query_time fallbacks)."""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from app.clients.keenable import (
    FetchedPage,
    KeenableClient,
    KeenableError,
    TimeMachineUnavailableError,
    VersionEntry,
)
from app.schemas import ExtractedClaim, HistoryProvider

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class HistoricalSnapshot:
    acquired_at: str
    url: str
    title: str
    content: str
    provider: HistoryProvider
    total_chars: int = 0


@dataclass(slots=True)
class HistoricalContext:
    provider: HistoryProvider = HistoryProvider.NONE
    snapshots: list[HistoricalSnapshot] = field(default_factory=list)
    time_machine_calls: int = 0
    search_calls: int = 0
    warnings: list[str] = field(default_factory=list)


def select_evenly_spaced_versions(
    versions: list[VersionEntry],
    *,
    max_snapshots: int,
    min_age_hours: int = 24,
) -> list[VersionEntry]:
    """Select up to `max_snapshots` past captures spread across the version timeline."""
    cutoff = datetime.now(UTC) - timedelta(hours=min_age_hours)
    eligible: list[VersionEntry] = []
    for entry in versions:
        try:
            dt = datetime.fromisoformat(entry.acquired_at)
        except ValueError:
            continue
        if dt <= cutoff:
            eligible.append(entry)

    if not eligible:
        return []

    # Sort oldest -> newest so sampling always includes earliest and most recent historical points
    eligible.sort(key=lambda v: v.acquired_at)
    if len(eligible) <= max_snapshots:
        return list(reversed(eligible))

    if max_snapshots == 1:
        return [eligible[-1]]

    step = (len(eligible) - 1) / (max_snapshots - 1)
    picked_indices = sorted({round(i * step) for i in range(max_snapshots)})
    picked = [eligible[i] for i in picked_indices]
    return list(reversed(picked))  # newest historical first


def canonical_history_url(url: str) -> str | None:
    """Return a cleaner canonical URL (without query/fragment or .md suffix) for archive fallback."""
    from urllib.parse import urlparse, urlunparse

    parsed = urlparse(url.strip())
    path = parsed.path or "/"
    changed = False
    if path.endswith(".md") and len(path) > 3:
        path = path[:-3]
        changed = True
    if parsed.query or parsed.fragment:
        changed = True
    if not changed:
        return None
    return urlunparse((parsed.scheme, parsed.netloc, path, "", "", ""))


async def fetch_historical_context(
    *,
    keenable: KeenableClient,
    url: str,
    domain: str,
    history_months: int,
    max_snapshots: int,
    enable_wayback_fallback: bool,
    session_id: str | None = None,
) -> HistoricalContext:
    """Retrieve past versions of the target webpage via Time Machine or archive fallbacks."""
    ctx = HistoricalContext()
    now = datetime.now(UTC)
    from_dt = now - timedelta(days=30 * history_months)
    collapse = "week" if history_months <= 2 else "month"
    canon_url = canonical_history_url(url)

    # 1) Primary: Keenable Time Machine
    try:
        lookup_url = url
        ctx.time_machine_calls += 1
        versions = await keenable.time_machine_versions(
            lookup_url,
            from_dt=from_dt,
            to_dt=now,
            collapse=collapse,
            limit=48,
            session_id=session_id,
        )
        if not versions and canon_url:
            lookup_url = canon_url
            ctx.time_machine_calls += 1
            versions = await keenable.time_machine_versions(
                lookup_url,
                from_dt=from_dt,
                to_dt=now,
                collapse=collapse,
                limit=48,
                session_id=session_id,
            )
        chosen = select_evenly_spaced_versions(versions, max_snapshots=max_snapshots)
        if chosen:
            tasks = [
                keenable.time_machine_fetch(
                    [lookup_url],
                    as_of=v.acquired_at,
                    max_chars=24000,
                    session_id=session_id,
                )
                for v in chosen
            ]
            ctx.time_machine_calls += len(tasks)
            batches = await asyncio.gather(*tasks, return_exceptions=True)
            for v, batch in zip(chosen, batches):
                if isinstance(batch, Exception) or not batch:
                    continue
                page: FetchedPage = batch[0]
                if page.ok:
                    ctx.snapshots.append(
                        HistoricalSnapshot(
                            acquired_at=page.acquired_at or v.acquired_at,
                            url=page.url or lookup_url,
                            title=page.title,
                            content=page.content,
                            provider=HistoryProvider.KEENABLE_TIME_MACHINE,
                            total_chars=page.total_chars,
                        )
                    )
            if ctx.snapshots:
                ctx.provider = HistoryProvider.KEENABLE_TIME_MACHINE
                return ctx
    except TimeMachineUnavailableError as exc:
        ctx.warnings.append(
            f"Keenable Time Machine unavailable ({exc.code or 'disabled'}); trying archive fallback."
        )
    except KeenableError as exc:
        logger.warning("Keenable Time Machine failed for %s: %s", url, exc)
        ctx.warnings.append(f"Keenable Time Machine error: {exc}; trying archive fallback.")

    # 2) Fallback A: Wayback Machine CDX + direct archive fetch
    if enable_wayback_fallback:
        wb_versions = await keenable.wayback_versions(
            url,
            from_dt=from_dt,
            to_dt=now,
            limit=24,
        )
        if not wb_versions and canon_url:
            wb_versions = await keenable.wayback_versions(
                canon_url,
                from_dt=from_dt,
                to_dt=now,
                limit=24,
            )
        chosen_wb = select_evenly_spaced_versions(wb_versions, max_snapshots=max_snapshots)
        if chosen_wb:
            tasks = [
                keenable.fetch_wayback_snapshot(
                    v.archive_url,
                    acquired_at=v.acquired_at,
                    max_chars=24000,
                )
                for v in chosen_wb
                if v.archive_url
            ]
            pages = await asyncio.gather(*tasks, return_exceptions=True)
            for page in pages:
                if isinstance(page, Exception) or not page.ok:
                    continue
                ctx.snapshots.append(
                    HistoricalSnapshot(
                        acquired_at=page.acquired_at or "",
                        url=page.url,
                        title=page.title,
                        content=page.content,
                        provider=HistoryProvider.WAYBACK_FALLBACK,
                        total_chars=page.total_chars,
                    )
                )
            if ctx.snapshots:
                ctx.provider = HistoryProvider.WAYBACK_FALLBACK
                return ctx

    # 3) Fallback B: Keenable Search with `query_time` on the target domain
    if domain:
        try:
            ctx.search_calls += 1
            lookback_delta = f"{max(1, min(history_months, 12))}mo"
            path_tokens = [
                tok
                for tok in re.split(r"[/\-_.]+", url.split("://", 1)[-1].split("?", 1)[0])
                if tok and tok.lower() not in {"www", "com", "org", "net", "io", "ai", "app", "html", "md"}
                and tok.lower() not in domain.lower()
            ]
            topic = " ".join(path_tokens[:5]) or "pricing terms policy claims"
            results = await keenable.search(
                f"{domain} {topic}",
                site=domain,
                query_time=lookback_delta,
                max_results=min(3, max_snapshots),
                snippet_max_length=2500,
                session_id=session_id,
            )
            for r in results:
                if r.snippet.strip():
                    ctx.snapshots.append(
                        HistoricalSnapshot(
                            acquired_at=r.acquired_at or f"~{lookback_delta} ago",
                            url=r.url,
                            title=r.title,
                            content=r.snippet,
                            provider=HistoryProvider.KEENABLE_QUERY_TIME,
                            total_chars=len(r.snippet),
                        )
                    )
            if ctx.snapshots:
                ctx.provider = HistoryProvider.KEENABLE_QUERY_TIME
                return ctx
        except KeenableError as exc:
            logger.debug("Keenable query_time fallback failed: %s", exc)

    return ctx


_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "your", "have", "will",
    "are", "was", "were", "been", "into", "more", "than", "over", "under", "our",
    "you", "they", "their", "about", "only", "just", "most", "very", "site", "page",
}


def extract_relevant_excerpt(
    snapshot_content: str,
    claim: ExtractedClaim,
    *,
    snapshot_title: str = "",
    max_chars: int = 1600,
) -> str:
    """Locate the most relevant window in a historical snapshot for a specific claim."""
    title_prefix = f"[Snapshot Title: {snapshot_title.strip()}]\n" if snapshot_title.strip() else ""
    budget = max(300, max_chars - len(title_prefix))

    if len(snapshot_content) <= budget:
        return f"{title_prefix}{snapshot_content}"

    tokens = re.findall(r"[a-zA-Z0-9$€£%]+", f"{claim.quote} {claim.normalized_claim}")
    keywords = {
        tok.lower()
        for tok in tokens
        if len(tok) >= 3 and tok.lower() not in _STOPWORDS
    }
    numeric_tokens = {tok.lower() for tok in tokens if any(ch.isdigit() for ch in tok)}
    numeric_tokens.update(n.lower() for n in claim.verifiable_numbers)

    lines = snapshot_content.splitlines()
    if not lines:
        return f"{title_prefix}{snapshot_content[:budget]}"

    scored: list[tuple[int, int]] = []
    for idx, line in enumerate(lines):
        low = line.lower()
        score = sum(2 for kw in keywords if kw in low)
        score += sum(4 for num in numeric_tokens if num in low)
        if score > 0:
            scored.append((score, idx))

    if not scored:
        return f"{title_prefix}{snapshot_content[:budget]}"

    scored.sort(key=lambda pair: pair[0], reverse=True)
    selected_indices: set[int] = set()
    for _, center in scored[:4]:
        for offset in range(-3, 5):
            pos = center + offset
            if 0 <= pos < len(lines):
                selected_indices.add(pos)

    excerpt_lines = [lines[i] for i in sorted(selected_indices)]
    joined = "\n".join(excerpt_lines)
    if len(joined) > budget:
        return f"{title_prefix}{joined[:budget]}..."
    return f"{title_prefix}{joined}"
