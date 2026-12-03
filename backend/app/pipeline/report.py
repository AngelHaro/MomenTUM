"""Trust score calculation, risk grading, and Markdown report rendering."""

from __future__ import annotations

from collections import Counter

from app.schemas import (
    ClaimImportance,
    ClaimVerificationResult,
    RiskLevel,
    Verdict,
    VerificationReport,
)

_VERDICT_SCORE: dict[Verdict, float] = {
    Verdict.VERIFIED: 100.0,
    Verdict.MOSTLY_TRUE: 82.0,
    Verdict.UNVERIFIED: 58.0,
    Verdict.MIXED: 50.0,
    Verdict.CHANGED_SILENTLY: 35.0,
    Verdict.MISLEADING: 22.0,
    Verdict.FALSE: 5.0,
}

_IMPORTANCE_WEIGHT: dict[ClaimImportance, float] = {
    ClaimImportance.HIGH: 2.0,
    ClaimImportance.MEDIUM: 1.2,
    ClaimImportance.LOW: 0.7,
}

_VERDICT_BADGE: dict[Verdict, str] = {
    Verdict.VERIFIED: "VERIFIED",
    Verdict.MOSTLY_TRUE: "MOSTLY TRUE",
    Verdict.MIXED: "MIXED",
    Verdict.MISLEADING: "MISLEADING",
    Verdict.FALSE: "FALSE",
    Verdict.CHANGED_SILENTLY: "CHANGED SILENTLY",
    Verdict.UNVERIFIED: "UNVERIFIED",
}


def compute_trust_score_and_risk(
    claims: list[ClaimVerificationResult],
) -> tuple[int, RiskLevel]:
    """Compute a weighted 0–100 trust score and overall risk classification."""
    if not claims:
        return 70, RiskLevel.LOW

    weighted_sum = 0.0
    total_weight = 0.0
    false_or_misleading_high = 0
    false_or_misleading_total = 0

    for item in claims:
        base = _VERDICT_SCORE.get(item.verdict, 55.0)
        imp_w = _IMPORTANCE_WEIGHT.get(item.claim.importance, 1.0)
        conf_w = 0.4 + 0.6 * max(0.0, min(1.0, item.confidence))
        weight = imp_w * conf_w
        weighted_sum += base * weight
        total_weight += weight

        if item.verdict in {Verdict.FALSE, Verdict.MISLEADING, Verdict.CHANGED_SILENTLY}:
            false_or_misleading_total += 1
            if item.claim.importance == ClaimImportance.HIGH:
                false_or_misleading_high += 1

    score = round(weighted_sum / total_weight) if total_weight > 0 else 70
    score = max(0, min(100, score))

    if score < 35 or false_or_misleading_high >= 2:
        risk = RiskLevel.CRITICAL
    elif score < 55 or false_or_misleading_high >= 1 or false_or_misleading_total >= 2:
        risk = RiskLevel.HIGH
    elif score < 78 or false_or_misleading_total >= 1:
        risk = RiskLevel.MEDIUM
    else:
        risk = RiskLevel.LOW

    return score, risk


def compute_counts(claims: list[ClaimVerificationResult]) -> tuple[dict[str, int], dict[str, int]]:
    verdicts = Counter(c.verdict.value for c in claims)
    categories = Counter(c.claim.category.value for c in claims)
    return dict(verdicts), dict(categories)


def build_fallback_executive_summary(
    *,
    domain: str,
    trust_score: int,
    overall_risk: RiskLevel,
    claims: list[ClaimVerificationResult],
    snapshot_count: int,
) -> str:
    if not claims:
        return (
            f"LiveVerify inspected {domain} (including {snapshot_count} historical snapshot(s)) "
            "and found no concrete, objectively checkable claims to flag."
        )

    verdicts, _ = compute_counts(claims)
    flagged = [
        c
        for c in claims
        if c.verdict in {Verdict.FALSE, Verdict.MISLEADING, Verdict.CHANGED_SILENTLY}
    ]
    verified = verdicts.get(Verdict.VERIFIED.value, 0) + verdicts.get(Verdict.MOSTLY_TRUE.value, 0)
    parts = [
        f"LiveVerify analyzed {len(claims)} claims on {domain} against {snapshot_count} historical snapshot(s) and external web sources, assigning a Trust Score of {trust_score}/100 ({overall_risk.value.upper()} risk).",
        f"{verified} claim(s) were supported and {len(flagged)} claim(s) were flagged as false, misleading, or silently changed.",
    ]
    if flagged:
        top = flagged[0]
        parts.append(
            f"Top concern [{top.verdict.value}]: {top.summary}"
        )
    return " ".join(parts)


def render_markdown_report(report: VerificationReport) -> str:
    """Render a VerificationReport as a clean, shareable Markdown document."""
    lines: list[str] = [
        f"# LiveVerify Report: {report.page_title or report.domain}",
        "",
        f"- **URL:** {report.url}",
        f"- **Checked At (UTC):** {report.checked_at.isoformat()}",
        f"- **Trust Score:** **{report.trust_score}/100** (`{report.overall_risk.value.upper()} RISK`)",
        f"- **Report ID:** `{report.report_id}`",
        "",
        "## Executive Summary",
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
            "## Historical Website Snapshots Inspected",
            "",
            "| Captured (UTC) | Provider | Title | Notable Changes |",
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
        "## Claim Verification Summary",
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

    lines.extend(["## Detailed Claim Findings", ""])
    for item in report.claims:
        badge = _VERDICT_BADGE.get(item.verdict, item.verdict.value.upper())
        lines.extend([
            f"### {item.claim.id.upper()}: {badge} ({int(item.confidence * 100)}% confidence)",
            "",
            f"- **Category:** `{item.claim.category.value}` | **Importance:** `{item.claim.importance.value}`",
            f"- **Quote:** > {item.claim.quote}",
            f"- **Verdict Summary:** {item.summary}",
        ])
        if item.price_or_policy_delta:
            lines.append(f"- **Detected Delta:** `{item.price_or_policy_delta}`")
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
        (f"*Generated by LiveVerify in {m.total_latency_ms}ms "
        f"(Fetch: {m.fetch_ms}ms, Extraction: {m.extraction_ms}ms, History: {m.history_ms}ms, Verification: {m.verification_ms}ms) "
        f"using LLM `{m.llm_provider}/{m.llm_model}` and history provider `{m.history_provider.value}`.*"),
    ])
    return "\n".join(lines)
