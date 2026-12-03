"""Direct claim audit summary, flagged-first sorting, and Markdown report rendering."""

from __future__ import annotations

from collections import Counter

from app.schemas import (
    ClaimVerificationResult,
    OverallStatus,
    Verdict,
    VerificationReport,
)

_VERDICT_BADGE: dict[Verdict, str] = {
    Verdict.VERIFIED: "VERIFIED",
    Verdict.MOSTLY_TRUE: "MOSTLY TRUE",
    Verdict.MIXED: "MIXED",
    Verdict.MISLEADING: "MISLEADING",
    Verdict.FALSE: "FALSE",
    Verdict.CHANGED_SILENTLY: "CHANGED SILENTLY",
    Verdict.UNVERIFIED: "UNVERIFIED",
}

_VERDICT_SORT_PRIORITY: dict[Verdict, int] = {
    Verdict.FALSE: 0,
    Verdict.MISLEADING: 1,
    Verdict.CHANGED_SILENTLY: 2,
    Verdict.MIXED: 3,
    Verdict.UNVERIFIED: 4,
    Verdict.MOSTLY_TRUE: 5,
    Verdict.VERIFIED: 6,
}


def sort_claims_flagged_first(
    claims: list[ClaimVerificationResult],
) -> list[ClaimVerificationResult]:
    """Order claims so false, misleading, and silently changed items surface at the top."""
    return sorted(
        claims,
        key=lambda item: (_VERDICT_SORT_PRIORITY.get(item.verdict, 4), -item.confidence),
    )


def summarize_claim_audit(
    claims: list[ClaimVerificationResult],
) -> tuple[OverallStatus, str, int, int, int]:
    """Compute direct claim audit status without any numeric trust score.

    Returns (overall_status, status_headline, verified_count, flagged_count, silent_change_count).
    """
    if not claims:
        return (
            OverallStatus.NO_CLAIMS,
            "No concrete verifiable claims detected",
            0,
            0,
            0,
        )

    false_or_misleading = sum(
        1 for c in claims if c.verdict in {Verdict.FALSE, Verdict.MISLEADING}
    )
    silent_changes = sum(1 for c in claims if c.verdict == Verdict.CHANGED_SILENTLY)
    verified = sum(
        1 for c in claims if c.verdict in {Verdict.VERIFIED, Verdict.MOSTLY_TRUE}
    )
    mixed_or_unverified = len(claims) - false_or_misleading - silent_changes - verified
    flagged_total = false_or_misleading + silent_changes

    if false_or_misleading > 0:
        parts = [f"{false_or_misleading} false/misleading claim(s)"]
        if silent_changes > 0:
            parts.append(f"{silent_changes} silent change(s)")
        headline = f"{' & '.join(parts)} detected out of {len(claims)} checked"
        return OverallStatus.ISSUES_FOUND, headline, verified, flagged_total, silent_changes

    if silent_changes > 0:
        headline = f"{silent_changes} silent historical change(s) detected out of {len(claims)} checked"
        return OverallStatus.SILENT_CHANGES, headline, verified, flagged_total, silent_changes

    if mixed_or_unverified == 0 and verified == len(claims):
        headline = f"All {verified} checked claim(s) verified accurate"
        return OverallStatus.ALL_VERIFIED, headline, verified, 0, 0

    headline = f"{verified} of {len(claims)} claim(s) verified; {mixed_or_unverified} mixed or unverified"
    return OverallStatus.MIXED, headline, verified, 0, 0


def compute_counts(claims: list[ClaimVerificationResult]) -> tuple[dict[str, int], dict[str, int]]:
    verdicts = Counter(c.verdict.value for c in claims)
    categories = Counter(c.claim.category.value for c in claims)
    return dict(verdicts), dict(categories)


def build_fallback_executive_summary(
    *,
    domain: str,
    status_headline: str,
    claims: list[ClaimVerificationResult],
    snapshot_count: int,
) -> str:
    if not claims:
        return (
            f"LiveVerify inspected {domain} (including {snapshot_count} historical snapshot(s)) "
            "and found no concrete prices, discounts, feature specs, or policy claims to audit."
        )

    flagged = [
        c
        for c in claims
        if c.verdict in {Verdict.FALSE, Verdict.MISLEADING, Verdict.CHANGED_SILENTLY}
    ]
    parts = [
        f"LiveVerify audited {len(claims)} concrete claim(s) on {domain} against {snapshot_count} past website snapshot(s) and independent external sources: {status_headline}.",
    ]
    if flagged:
        top = flagged[0]
        delta_str = f" ({top.price_or_policy_delta})" if top.price_or_policy_delta else ""
        parts.append(f"Primary issue [{top.verdict.value.upper()}]: {top.summary}{delta_str}")
    return " ".join(parts)


def render_markdown_report(report: VerificationReport) -> str:
    """Render a VerificationReport as a clean, shareable Markdown document (no trust score)."""
    lines: list[str] = [
        f"# LiveVerify Claim Audit: {report.page_title or report.domain}",
        "",
        f"- **URL:** {report.url}",
        f"- **Checked At (UTC):** {report.checked_at.isoformat()}",
        f"- **Audit Result:** **{report.status_headline}** (`{report.overall_status.value.upper()}`)",
        f"- **Breakdown:** {report.verified_count} verified | {report.flagged_count} flagged ({report.silent_change_count} silent changes) | {len(report.claims)} total",
        f"- **Report ID:** `{report.report_id}`",
        "",
        "## Summary",
        "",
        report.executive_summary,
        "",
    ]

    if report.warnings:
        lines.extend(["### Notes & Warnings", ""])
        for w in report.warnings:
            lines.append(f"- {w}")
        lines.append("")

    if report.historical_timeline:
        lines.extend([
            "## Past Instances of This Website Inspected",
            "",
            "| Captured (UTC) | Provider | Title | Notable Differences vs. Today |",
            "| :--- | :--- | :--- | :--- |",
        ])
        for snap in report.historical_timeline:
            changes = "; ".join(snap.notable_changes) if snap.notable_changes else "Baseline snapshot"
            title = (snap.title or report.domain).replace("|", "\\|")
            lines.append(
                f"| `{snap.acquired_at}` | `{snap.provider.value}` | {title} | {changes} |"
            )
        lines.append("")

    lines.extend([
        "## Claim-by-Claim Audit",
        "",
        "| ID | Category | Verdict | Confidence | Claim |",
        "| :--- | :--- | :--- | :---: | :--- |",
    ])
    for item in report.claims:
        badge = _VERDICT_BADGE.get(item.verdict, item.verdict.value.upper())
        claim_text = item.claim.normalized_claim.replace("|", "\\|")
        lines.append(
            f"| `{item.claim.id}` | `{item.claim.category.value}` | **{badge}** | {int(item.confidence * 100)}% | {claim_text} |"
        )
    lines.append("")

    lines.extend(["## Detailed Findings & Evidence", ""])
    for item in report.claims:
        badge = _VERDICT_BADGE.get(item.verdict, item.verdict.value.upper())
        lines.extend([
            f"### {item.claim.id.upper()}: {badge} ({int(item.confidence * 100)}% confidence)",
            "",
            f"- **Category:** `{item.claim.category.value}` | **Importance:** `{item.claim.importance.value}`",
            f"- **Quote:** > {item.claim.quote}",
            f"- **Finding:** {item.summary}",
        ])
        if item.price_or_policy_delta:
            lines.append(f"- **Claimed vs. Historical / Actual:** `{item.price_or_policy_delta}`")
        if item.historical_finding:
            lines.append(f"- **Past Website Instances:** {item.historical_finding}")
        if item.external_finding:
            lines.append(f"- **External Sources:** {item.external_finding}")
        if item.evidence:
            lines.append("- **Citations:**")
            for ev in item.evidence[:6]:
                ts = f" *(captured {ev.acquired_at})*" if ev.acquired_at else ""
                lines.append(
                    f"  - [{ev.stance.value.upper()} / {ev.source_type}] [{ev.title}]({ev.url}){ts}"
                )
        lines.append("")

    m = report.metrics
    lines.extend([
        "---",
        (
            f"*Generated by LiveVerify in {m.total_latency_ms}ms "
            f"(Fetch: {m.fetch_ms}ms, Extraction: {m.extraction_ms}ms, History: {m.history_ms}ms, Verification: {m.verification_ms}ms) "
            f"using LLM `{m.llm_provider}/{m.llm_model}` and history provider `{m.history_provider.value}`.*"
        ),
    ])
    return "\n".join(lines)
