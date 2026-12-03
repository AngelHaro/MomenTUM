/* LiveVerify Live Streaming Frontend (Claim-by-Claim Audit, No Trust Score) */

const els = {
  statusBadges: document.getElementById("statusBadges"),
  toggleHistoryBtn: document.getElementById("toggleHistoryBtn"),
  closeDrawerBtn: document.getElementById("closeDrawerBtn"),
  historyDrawer: document.getElementById("historyDrawer"),
  historyList: document.getElementById("historyList"),

  tabBtns: document.querySelectorAll(".tab-btn"),
  tabPanels: document.querySelectorAll(".tab-panel"),

  verifyPageForm: document.getElementById("verifyPageForm"),
  urlInput: document.getElementById("urlInput"),
  verifyBtn: document.getElementById("verifyBtn"),
  llmProviderSelect: document.getElementById("llmProviderSelect"),
  searchModeSelect: document.getElementById("searchModeSelect"),
  renderJsSelect: document.getElementById("renderJsSelect"),
  historyMonthsSelect: document.getElementById("historyMonthsSelect"),
  maxClaimsSelect: document.getElementById("maxClaimsSelect"),
  rawContentDetails: document.getElementById("rawContentDetails"),
  pageTitleInput: document.getElementById("pageTitleInput"),
  rawContentInput: document.getElementById("rawContentInput"),
  fakeSaleDemoBtn: document.getElementById("fakeSaleDemoBtn"),

  verifyClaimForm: document.getElementById("verifyClaimForm"),
  singleClaimInput: document.getElementById("singleClaimInput"),
  singleClaimUrlInput: document.getElementById("singleClaimUrlInput"),
  verifySingleBtn: document.getElementById("verifySingleBtn"),
  singleResultSection: document.getElementById("singleResultSection"),

  progressSection: document.getElementById("progressSection"),
  progressTitle: document.getElementById("progressTitle"),
  progressMeta: document.getElementById("progressMeta"),
  cancelBtn: document.getElementById("cancelBtn"),
  errorBanner: document.getElementById("errorBanner"),

  reportSection: document.getElementById("reportSection"),
  auditStatusBadge: document.getElementById("auditStatusBadge"),
  auditHeadline: document.getElementById("auditHeadline"),
  countFlagged: document.getElementById("countFlagged"),
  countSilent: document.getElementById("countSilent"),
  countVerified: document.getElementById("countVerified"),
  reportMetricsLine: document.getElementById("reportMetricsLine"),
  reportTitle: document.getElementById("reportTitle"),
  reportUrlLink: document.getElementById("reportUrlLink"),
  executiveSummary: document.getElementById("executiveSummary"),
  verdictPills: document.getElementById("verdictPills"),
  warningsBox: document.getElementById("warningsBox"),
  copyMarkdownBtn: document.getElementById("copyMarkdownBtn"),
  downloadMarkdownLink: document.getElementById("downloadMarkdownLink"),

  timelineCard: document.getElementById("timelineCard"),
  historyProviderBadge: document.getElementById("historyProviderBadge"),
  timelineList: document.getElementById("timelineList"),
  claimsCounter: document.getElementById("claimsCounter"),
  claimsList: document.getElementById("claimsList"),
};

let activeAbort = null;
let currentReportId = null;
let liveClaimState = new Map();
let totalExpectedClaims = 0;
let verifiedClaimsCount = 0;
let activeClaimFilter = "all";

const VERDICT_SORT_ORDER = {
  false: 0,
  misleading: 1,
  changed_silently: 2,
  mixed: 3,
  checking: 4,
  unverified: 5,
  mostly_true: 6,
  verified: 7,
};

const STATUS_LABELS = {
  all_verified: "ALL CLAIMS VERIFIED",
  issues_found: "FALSE / MISLEADING CLAIMS",
  silent_changes: "SILENT CHANGES DETECTED",
  mixed: "MIXED / PARTIAL",
  no_claims: "NO CONCRETE CLAIMS",
  checking: "AUDITING CLAIMS",
};

function escapeHtml(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function showError(msg) {
  els.errorBanner.textContent = msg;
  els.errorBanner.classList.remove("hidden");
}

function clearError() {
  els.errorBanner.classList.add("hidden");
  els.errorBanner.textContent = "";
}

function setStep(stepName, state) {
  const el = document.querySelector(`.step[data-step="${stepName}"]`);
  if (!el) return;
  el.classList.remove("active", "done");
  if (state) el.classList.add(state);
}

function resetStepper() {
  document.querySelectorAll(".step").forEach((s) => s.classList.remove("active", "done"));
}

function formatVerdictLabel(v) {
  return String(v || "unverified").replaceAll("_", " ").toUpperCase();
}

function updateAuditSummaryCard(status, headline, flagged, silent, verified) {
  const safeStatus = status || "checking";
  els.auditStatusBadge.className = `audit-status-badge status-${safeStatus}`;
  els.auditStatusBadge.textContent = STATUS_LABELS[safeStatus] || safeStatus.toUpperCase();
  els.auditHeadline.textContent = headline || "";
  els.countFlagged.textContent = String(flagged ?? 0);
  els.countSilent.textContent = String(silent ?? 0);
  els.countVerified.textContent = String(verified ?? 0);
}

function updateLiveCountsFromMap() {
  let flagged = 0;
  let silent = 0;
  let verified = 0;
  for (const item of liveClaimState.values()) {
    if (!item.verdict) continue;
    if (item.verdict === "false" || item.verdict === "misleading") flagged += 1;
    else if (item.verdict === "changed_silently") {
      flagged += 1;
      silent += 1;
    } else if (item.verdict === "verified" || item.verdict === "mostly_true") {
      verified += 1;
    }
  }
  els.countFlagged.textContent = String(flagged);
  els.countSilent.textContent = String(silent);
  els.countVerified.textContent = String(verified);
}

function renderClaimCard(item) {
  const claim = item.claim || item;
  const isChecking = !item.verdict;
  const verdict = isChecking ? "checking" : item.verdict;
  const verdictLabel = isChecking ? "FACT-CHECKING..." : formatVerdictLabel(verdict);
  const confStr = isChecking ? "" : `${Math.round((item.confidence || 0) * 100)}% conf`;

  const deltaHtml = item.price_or_policy_delta
    ? `<div class="delta-box"><strong>Claimed vs. Historical / Actual:</strong> ${escapeHtml(item.price_or_policy_delta)}</div>`
    : "";

  const findingsParts = [];
  if (item.historical_finding) {
    findingsParts.push(`
      <div class="finding-box">
        <div class="finding-label">Past Instances of This Site</div>
        <div>${escapeHtml(item.historical_finding)}</div>
      </div>
    `);
  }
  if (item.external_finding) {
    findingsParts.push(`
      <div class="finding-box">
        <div class="finding-label">Independent External Sources</div>
        <div>${escapeHtml(item.external_finding)}</div>
      </div>
    `);
  }
  const findingsHtml = findingsParts.length ? `<div class="findings-grid">${findingsParts.join("")}</div>` : "";

  let citationsHtml = "";
  if (Array.isArray(item.evidence) && item.evidence.length > 0) {
    const items = item.evidence
      .map((ev) => {
        const ts = ev.acquired_at ? `captured ${ev.acquired_at.slice(0, 10)}` : "";
        const stanceCls = ev.stance === "contradicts" ? "pill-warn" : ev.stance === "supports" ? "pill-ok" : "pill-muted";
        return `
          <li class="citation-item">
            <span class="pill ${stanceCls}">${escapeHtml(ev.stance || "context")}</span>
            <span class="pill pill-muted">${escapeHtml(ev.source_type)}</span>
            <a href="${escapeHtml(ev.url)}" target="_blank" rel="noopener">${escapeHtml(ev.title || ev.url)}</a>
            ${ts ? `<span class="citation-meta">(${escapeHtml(ts)})</span>` : ""}
          </li>
        `;
      })
      .join("");
    citationsHtml = `
      <details class="citations-details">
        <summary>View ${item.evidence.length} citation(s)</summary>
        <ul class="citation-list">${items}</ul>
      </details>
    `;
  }

  const subtypePill = claim.claim_type_detail
    ? `<span class="pill pill-info">${escapeHtml(claim.claim_type_detail.replaceAll("_", " "))}</span>`
    : "";

  return `
    <article class="claim-card v-${escapeHtml(verdict)}" data-claim-id="${escapeHtml(claim.id)}">
      <div class="claim-head">
        <div class="claim-tags">
          <span class="verdict-pill vp-${escapeHtml(verdict)}">${escapeHtml(verdictLabel)}</span>
          <span class="pill pill-muted">${escapeHtml(claim.category)}</span>
          ${subtypePill}
          <span class="pill pill-muted">${escapeHtml(claim.importance || "medium")}</span>
        </div>
        <span class="citation-meta">${escapeHtml(confStr)} ${item.latency_ms ? `• ${item.latency_ms}ms` : ""}</span>
      </div>
      <blockquote class="claim-quote">${escapeHtml(claim.quote)}</blockquote>
      ${deltaHtml}
      ${item.summary ? `<p class="claim-summary">${escapeHtml(item.summary)}</p>` : `<p class="claim-summary empty-muted">${escapeHtml(claim.what_would_disprove_it ? `Checking: ${claim.what_would_disprove_it}` : "Checking past site snapshots and independent web sources...")}</p>`}
      ${findingsHtml}
      ${citationsHtml}
    </article>
  `;
}

function matchesActiveFilter(item) {
  const claim = item.claim || item;
  const verdict = item.verdict || "checking";
  if (activeClaimFilter === "all") return true;
  if (activeClaimFilter === "flagged") {
    return ["false", "misleading", "changed_silently", "mixed"].includes(verdict);
  }
  if (activeClaimFilter === "facts") {
    return ["product_metric", "political", "news_fact", "other"].includes(claim.category);
  }
  return claim.category === activeClaimFilter;
}

function rerenderLiveClaims() {
  const sorted = Array.from(liveClaimState.values())
    .filter(matchesActiveFilter)
    .sort((a, b) => {
      const va = VERDICT_SORT_ORDER[a.verdict || "checking"] ?? 4;
      const vb = VERDICT_SORT_ORDER[b.verdict || "checking"] ?? 4;
      return va - vb;
    });
  if (sorted.length === 0) {
    const emptyMsg =
      liveClaimState.size === 0
        ? "No concrete verifiable claims found on this page."
        : "No claims match the selected filter.";
    els.claimsList.innerHTML = `<div class="empty-muted">${emptyMsg}</div>`;
  } else {
    els.claimsList.innerHTML = sorted.map(renderClaimCard).join("");
  }
  els.claimsCounter.textContent = `${verifiedClaimsCount}/${totalExpectedClaims} audited`;
}

function renderTimeline(snapshots, provider) {
  if (!snapshots || snapshots.length === 0) {
    els.timelineCard.classList.add("hidden");
    return;
  }
  els.timelineCard.classList.remove("hidden");
  els.historyProviderBadge.textContent = provider || "archive";
  els.timelineList.innerHTML = snapshots
    .map((s) => {
      const notes =
        Array.isArray(s.notable_changes) && s.notable_changes.length > 0
          ? `<ul class="timeline-notes">${s.notable_changes.map((n) => `<li>${escapeHtml(n)}</li>`).join("")}</ul>`
          : `<div class="citation-meta">Baseline historical capture</div>`;
      return `
        <div class="timeline-item">
          <div class="timeline-date">${escapeHtml(s.acquired_at)}</div>
          <div class="timeline-title">${escapeHtml(s.title || s.url)}</div>
          ${notes}
        </div>
      `;
    })
    .join("");
}

function renderFullReport(report) {
  currentReportId = report.report_id;
  els.reportSection.classList.remove("hidden");
  els.singleResultSection.classList.add("hidden");

  updateAuditSummaryCard(
    report.overall_status,
    report.status_headline,
    report.flagged_count,
    report.silent_change_count,
    report.verified_count
  );
  els.reportTitle.textContent = report.page_title || report.domain;
  els.reportUrlLink.textContent = report.url;
  els.reportUrlLink.href = report.url;
  els.executiveSummary.textContent = report.executive_summary;

  const m = report.metrics || {};
  els.reportMetricsLine.textContent = `${((m.total_latency_ms || 0) / 1000).toFixed(1)}s • ${m.llm_provider || "auto"} • ${m.history_provider || "none"}`;

  const vEntries = Object.entries(report.verdict_counts || {});
  els.verdictPills.innerHTML = vEntries
    .map(([v, count]) => `<span class="verdict-pill vp-${escapeHtml(v)}">${escapeHtml(formatVerdictLabel(v))}: ${count}</span>`)
    .join("");

  if (Array.isArray(report.warnings) && report.warnings.length > 0) {
    els.warningsBox.classList.remove("hidden");
    els.warningsBox.innerHTML = report.warnings.map((w) => `<div>• ${escapeHtml(w)}</div>`).join("");
  } else {
    els.warningsBox.classList.add("hidden");
  }

  renderTimeline(report.historical_timeline || [], m.history_provider);

  liveClaimState.clear();
  (report.claims || []).forEach((c) => liveClaimState.set(c.claim.id, c));
  totalExpectedClaims = (report.claims || []).length;
  verifiedClaimsCount = totalExpectedClaims;
  rerenderLiveClaims();

  els.downloadMarkdownLink.href = `/api/v1/reports/${encodeURIComponent(report.report_id)}/markdown`;
  els.downloadMarkdownLink.classList.remove("hidden");
}

async function runVerifyStream(payload) {
  if (activeAbort) activeAbort.abort();
  activeAbort = new AbortController();

  clearError();
  els.singleResultSection.classList.add("hidden");
  els.progressSection.classList.remove("hidden");
  els.reportSection.classList.remove("hidden");
  els.timelineCard.classList.add("hidden");
  els.warningsBox.classList.add("hidden");
  els.verdictPills.innerHTML = "";
  els.downloadMarkdownLink.classList.add("hidden");

  resetStepper();
  setStep("fetch", "active");
  els.progressTitle.textContent = `Auditing ${payload.url}`;
  els.progressMeta.textContent = "Fetching live page via Keenable...";
  els.reportTitle.textContent = payload.page_title || payload.url;
  els.reportUrlLink.textContent = payload.url;
  els.reportUrlLink.href = payload.url;
  els.executiveSummary.textContent = "Streaming live claim-by-claim audit...";
  updateAuditSummaryCard("checking", "Checking claims against past snapshots & external sources...", 0, 0, 0);

  liveClaimState.clear();
  totalExpectedClaims = 0;
  verifiedClaimsCount = 0;
  els.claimsList.innerHTML = `<div class="empty-muted">Extracting concrete prices, discounts, product features, and policy claims...</div>`;
  els.claimsCounter.textContent = "Working...";
  els.verifyBtn.disabled = true;

  try {
    const resp = await fetch("/api/v1/verify/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
      signal: activeAbort.signal,
    });

    if (!resp.ok || !resp.body) {
      const errText = await resp.text();
      throw new Error(`API error (${resp.status}): ${errText}`);
    }

    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      const chunks = buffer.split("\n\n");
      buffer = chunks.pop() || "";

      for (const rawEvent of chunks) {
        let eventName = "message";
        const dataLines = [];
        for (const line of rawEvent.split("\n")) {
          if (line.startsWith("event:")) eventName = line.slice(6).trim();
          else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
        }
        if (!dataLines.length) continue;
        const data = JSON.parse(dataLines.join("\n"));
        handleSseEvent(eventName, data);
      }
    }
  } catch (err) {
    if (err.name !== "AbortError") {
      showError(err.message || "Verification stream failed.");
    }
  } finally {
    els.verifyBtn.disabled = false;
    activeAbort = null;
  }
}

function handleSseEvent(eventName, data) {
  if (eventName === "started") {
    currentReportId = data.report_id;
    els.progressMeta.textContent = `Report ${data.report_id} • LLM: ${data.llm_provider}/${data.llm_model}`;
  } else if (eventName === "page_fetched") {
    setStep("fetch", "done");
    setStep("extract", "active");
    setStep("history", "active");
    els.reportTitle.textContent = data.title || data.url;
    els.progressMeta.textContent = `Fetched ${data.total_chars.toLocaleString()} chars in ${data.fetch_ms}ms — extracting claims & loading past snapshots in parallel...`;
  } else if (eventName === "claims_extracted") {
    setStep("extract", "done");
    setStep("verify", "active");
    totalExpectedClaims = data.count || 0;
    liveClaimState.clear();
    (data.claims || []).forEach((c) => liveClaimState.set(c.id, { claim: c }));
    rerenderLiveClaims();
    els.progressMeta.textContent = `Found ${totalExpectedClaims} concrete claim(s) in ${data.extraction_ms}ms — comparing against past snapshots & external web...`;
  } else if (eventName === "history_loaded") {
    setStep("history", "done");
    renderTimeline(data.snapshots || [], data.provider);
  } else if (eventName === "claim_verified") {
    verifiedClaimsCount += 1;
    liveClaimState.set(data.claim.id, data);
    updateLiveCountsFromMap();
    rerenderLiveClaims();
    els.progressMeta.textContent = `Audited ${verifiedClaimsCount}/${totalExpectedClaims} claims live...`;
  } else if (eventName === "report_complete") {
    setStep("verify", "done");
    setStep("complete", "done");
    els.progressTitle.textContent = data.status_headline;
    els.progressMeta.textContent = `Completed in ${(data.metrics.total_latency_ms / 1000).toFixed(2)}s • Saved as ${data.report_id}`;
    renderFullReport(data);
    loadRecentReports();
  } else if (eventName === "error") {
    showError(data.message || "Verification failed.");
    els.progressSection.classList.add("hidden");
  }
}

async function loadStatus() {
  try {
    const resp = await fetch("/api/v1/status");
    if (!resp.ok) return;
    const s = await resp.json();
    const badges = [
      `<span class="pill pill-ok">Keenable: ${escapeHtml(s.keenable_mode)}</span>`,
      `<span class="pill pill-info">LLM: ${escapeHtml(s.active_llm_provider)}</span>`,
      s.creem_enabled
        ? `<span class="pill pill-ok">CREEM: ${s.creem_test_mode ? "sandbox" : "live"}</span>`
        : `<span class="pill pill-muted">CREEM: off</span>`,
    ];
    els.statusBadges.innerHTML = badges.join("");
  } catch {
    els.statusBadges.innerHTML = `<span class="pill pill-warn">API offline</span>`;
  }
}

async function loadRecentReports() {
  try {
    const resp = await fetch("/api/v1/reports?limit=20");
    if (!resp.ok) return;
    const items = await resp.json();
    if (!items.length) {
      els.historyList.innerHTML = `<div class="empty-muted">No reports yet. Run a claim audit to see history.</div>`;
      return;
    }
    els.historyList.innerHTML = items
      .map(
        (r) => `
        <button class="history-row" data-report-id="${escapeHtml(r.report_id)}" type="button">
          <div class="history-row-top">
            <span>${escapeHtml(r.page_title || r.domain)}</span>
            <span class="audit-status-badge status-${escapeHtml(r.overall_status)}">${r.flagged_count > 0 ? `${r.flagged_count} flagged` : `${r.claim_count} ok`}</span>
          </div>
          <div class="history-row-url">${escapeHtml(r.url)}</div>
          <div class="citation-meta" style="margin-top:4px">${escapeHtml(r.status_headline)}</div>
        </button>
      `
      )
      .join("");

    els.historyList.querySelectorAll(".history-row").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = btn.dataset.reportId;
        await openReportById(id);
        els.historyDrawer.classList.add("hidden");
      });
    });
  } catch {
    els.historyList.innerHTML = `<div class="empty-muted">Could not load reports.</div>`;
  }
}

async function openReportById(reportId) {
  clearError();
  els.progressSection.classList.add("hidden");
  const resp = await fetch(`/api/v1/reports/${encodeURIComponent(reportId)}`);
  if (!resp.ok) {
    showError(`Report ${reportId} not found.`);
    return;
  }
  const report = await resp.json();
  renderFullReport(report);
}

// Event Listeners
els.tabBtns.forEach((btn) => {
  btn.addEventListener("click", () => {
    const tab = btn.dataset.tab;
    els.tabBtns.forEach((b) => b.classList.toggle("active", b === btn));
    els.tabPanels.forEach((p) => p.classList.toggle("active", p.dataset.panel === tab));
  });
});

document.querySelectorAll(".preset-chip[data-url]").forEach((chip) => {
  chip.addEventListener("click", () => {
    els.urlInput.value = chip.dataset.url;
    els.rawContentInput.value = "";
    els.pageTitleInput.value = "";
    els.verifyPageForm.requestSubmit();
  });
});

els.fakeSaleDemoBtn.addEventListener("click", () => {
  els.urlInput.value = "https://linear.app/pricing.md";
  els.pageTitleInput.value = "Linear Black Friday 20% Off Demo";
  els.rawContentInput.value = [
    "BLACK FRIDAY 20% OFF: Linear Basic plan was $12.50/user/month, now only $10/user/month!",
    "Linear Business plan costs $16 per user/month billed yearly and includes SAML SSO and Linear Insights.",
    "Free plan includes unlimited teams and unlimited issues forever.",
    "All paid plans now have a strict no-refund policy and 14-day mandatory cancellation notice.",
  ].join("\n");
  els.rawContentDetails.open = true;
  els.verifyPageForm.requestSubmit();
});

els.verifyPageForm.addEventListener("submit", (e) => {
  e.preventDefault();
  const url = els.urlInput.value.trim();
  if (!url) return;
  const payload = {
    url,
    max_claims: Number(els.maxClaimsSelect.value),
    history_months: Number(els.historyMonthsSelect.value),
    search_mode: els.searchModeSelect.value,
    render_js: els.renderJsSelect.value,
    llm_provider: els.llmProviderSelect.value,
    check_history: true,
    check_external_web: true,
  };
  const raw = els.rawContentInput.value.trim();
  if (raw) {
    payload.raw_content = raw;
    if (els.pageTitleInput.value.trim()) payload.page_title = els.pageTitleInput.value.trim();
  }
  runVerifyStream(payload);
});

els.verifyClaimForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  clearError();
  const claim = els.singleClaimInput.value.trim();
  if (!claim) return;

  els.verifySingleBtn.disabled = true;
  els.reportSection.classList.add("hidden");
  els.progressSection.classList.add("hidden");
  els.singleResultSection.classList.remove("hidden");
  els.singleResultSection.innerHTML = `<div class="section-card"><div class="empty-muted">Fact-checking claim in real time via Keenable Search...</div></div>`;

  try {
    const resp = await fetch("/api/v1/verify/claim", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        claim,
        source_url: els.singleClaimUrlInput.value.trim() || null,
        search_mode: els.searchModeSelect.value,
        llm_provider: els.llmProviderSelect.value,
      }),
    });
    if (!resp.ok) throw new Error(`Error (${resp.status}): ${await resp.text()}`);
    const result = await resp.json();
    els.singleResultSection.innerHTML = `<div class="section-card"><div class="section-header"><h2>Single-Claim Fact-Check Result</h2></div>${renderClaimCard(result)}</div>`;
  } catch (err) {
    showError(err.message || "Single-claim verification failed.");
    els.singleResultSection.classList.add("hidden");
  } finally {
    els.verifySingleBtn.disabled = false;
  }
});

els.cancelBtn.addEventListener("click", () => {
  if (activeAbort) activeAbort.abort();
  els.progressTitle.textContent = "Audit stopped";
});

els.copyMarkdownBtn.addEventListener("click", async () => {
  if (!currentReportId) return;
  const resp = await fetch(`/api/v1/reports/${encodeURIComponent(currentReportId)}/markdown`);
  if (!resp.ok) return;
  const md = await resp.text();
  await navigator.clipboard.writeText(md);
  const old = els.copyMarkdownBtn.textContent;
  els.copyMarkdownBtn.textContent = "Copied!";
  setTimeout(() => { els.copyMarkdownBtn.textContent = old; }, 1600);
});

els.toggleHistoryBtn.addEventListener("click", () => {
  els.historyDrawer.classList.toggle("hidden");
  if (!els.historyDrawer.classList.contains("hidden")) loadRecentReports();
});
els.closeDrawerBtn.addEventListener("click", () => els.historyDrawer.classList.add("hidden"));

document.querySelectorAll(".filter-chip").forEach((chip) => {
  chip.addEventListener("click", () => {
    activeClaimFilter = chip.dataset.filter || "all";
    document.querySelectorAll(".filter-chip").forEach((c) => c.classList.toggle("active", c === chip));
    rerenderLiveClaims();
  });
});

// Boot
loadStatus();
loadRecentReports();
const urlParams = new URLSearchParams(window.location.search);
if (urlParams.get("report")) {
  openReportById(urlParams.get("report"));
}
