/* LiveVerify Chrome MV3 Extension Popup (Cloud-Hosted Default, No Trust Score) */

const DEFAULT_API_BASE = "https://box-node-7bcf0376c6856dc1-8000.on.boat.dev";

const VERDICT_SORT = {
  false: 0,
  misleading: 1,
  changed_silently: 2,
  mixed: 3,
  checking: 4,
  unverified: 5,
  mostly_true: 6,
  verified: 7,
};

const STATUS_LABEL = {
  all_verified: "ALL CLAIMS VERIFIED",
  issues_found: "MISLEADING / FALSE CLAIMS",
  silent_changes: "SILENT CHANGES",
  mixed: "MIXED / PARTIAL",
  no_claims: "NO CONCRETE CLAIMS",
};

const els = {
  clearHighlightsBtn: document.getElementById("clearHighlightsBtn"),
  settingsToggle: document.getElementById("settingsToggle"),
  settingsPanel: document.getElementById("settingsPanel"),
  apiBaseInput: document.getElementById("apiBaseInput"),
  providerSelect: document.getElementById("providerSelect"),
  saveSettingsBtn: document.getElementById("saveSettingsBtn"),
  currentTabTitle: document.getElementById("currentTabTitle"),
  currentTabUrl: document.getElementById("currentTabUrl"),
  scanPageBtn: document.getElementById("scanPageBtn"),
  statusLine: document.getElementById("statusLine"),
  errorLine: document.getElementById("errorLine"),
  summaryCard: document.getElementById("summaryCard"),
  statusBadge: document.getElementById("statusBadge"),
  statusHeadline: document.getElementById("statusHeadline"),
  openFullReport: document.getElementById("openFullReport"),
  execSummary: document.getElementById("execSummary"),
  claimsWrap: document.getElementById("claimsWrap"),
};

let activeTab = null;
const claimsMap = new Map();

function esc(s) {
  return String(s ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

async function getConfig() {
  return new Promise((resolve) => {
    chrome.storage.local.get(
      { apiBase: DEFAULT_API_BASE, provider: "auto" },
      (items) => resolve(items)
    );
  });
}

async function init() {
  const cfg = await getConfig();
  els.apiBaseInput.value = cfg.apiBase;
  els.providerSelect.value = cfg.provider;

  const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
  activeTab = tabs[0] || null;
  if (activeTab) {
    els.currentTabTitle.textContent = activeTab.title || "Current Tab";
    els.currentTabUrl.textContent = activeTab.url || "";
  }
}

async function injectHighlighter(tabId) {
  try {
    await chrome.scripting.executeScript({
      target: { tabId },
      files: ["highlighter.js"],
    });
  } catch {
    // Ignore on restricted browser internal pages
  }
}

async function highlightClaimOnPage(tabId, result) {
  try {
    await chrome.scripting.executeScript({
      target: { tabId },
      func: (payload) => window.__liveVerifyHighlightClaim?.(payload),
      args: [result],
    });
  } catch {
    // Best-effort highlight
  }
}

async function scrollToClaimOnPage(tabId, claimId) {
  try {
    await chrome.scripting.executeScript({
      target: { tabId },
      func: (id) => window.__liveVerifyScrollTo?.(id),
      args: [claimId],
    });
  } catch {
    // Best-effort scroll
  }
}

els.clearHighlightsBtn.addEventListener("click", async () => {
  if (!activeTab?.id) return;
  try {
    await chrome.scripting.executeScript({
      target: { tabId: activeTab.id },
      func: () => window.__liveVerifyClearHighlights?.(),
    });
  } catch {
    // Ignore
  }
});

els.settingsToggle.addEventListener("click", () => {
  els.settingsPanel.classList.toggle("hidden");
});

els.saveSettingsBtn.addEventListener("click", () => {
  const apiBase = (els.apiBaseInput.value.trim() || DEFAULT_API_BASE).replace(/\/+$/, "");
  const provider = els.providerSelect.value;
  chrome.storage.local.set({ apiBase, provider }, () => {
    els.settingsPanel.classList.add("hidden");
  });
});

function renderClaims() {
  const ordered = Array.from(claimsMap.values()).sort((a, b) => {
    return (VERDICT_SORT[a.verdict || "checking"] ?? 4) - (VERDICT_SORT[b.verdict || "checking"] ?? 4);
  });

  els.claimsWrap.innerHTML = ordered
    .map((item) => {
      const c = item.claim || item;
      const verdict = item.verdict || "checking";
      const label = verdict === "checking" ? "CHECKING..." : verdict.replaceAll("_", " ").toUpperCase();
      return `
        <div class="claim-item v-${esc(verdict)}" data-claim-id="${esc(c.id)}" title="Click to scroll to this claim on the page">
          <div class="claim-top">
            <span class="claim-verdict">${esc(label)}</span>
            <span class="claim-cat">${esc(c.category)}</span>
          </div>
          <div class="claim-quote">${esc(c.quote)}</div>
          ${item.price_or_policy_delta ? `<div class="claim-delta">${esc(item.price_or_policy_delta)}</div>` : ""}
          <div class="claim-note">${esc(item.summary || "Comparing against past site snapshots & independent sources...")}</div>
        </div>
      `;
    })
    .join("");

  els.claimsWrap.querySelectorAll(".claim-item[data-claim-id]").forEach((card) => {
    card.addEventListener("click", () => {
      if (activeTab?.id) scrollToClaimOnPage(activeTab.id, card.dataset.claimId);
    });
  });
}

els.scanPageBtn.addEventListener("click", async () => {
  if (!activeTab || !activeTab.id || !activeTab.url) return;

  els.errorLine.classList.add("hidden");
  els.summaryCard.classList.add("hidden");
  els.claimsWrap.innerHTML = "";
  claimsMap.clear();
  els.scanPageBtn.disabled = true;
  els.statusLine.classList.remove("hidden");
  els.statusLine.textContent = "Capturing live rendered DOM text (including JS prices & features)...";

  try {
    await injectHighlighter(activeTab.id);
    await chrome.scripting.executeScript({
      target: { tabId: activeTab.id },
      func: () => window.__liveVerifyClearHighlights?.(),
    });

    const [{ result: domCapture }] = await chrome.scripting.executeScript({
      target: { tabId: activeTab.id },
      func: () => ({
        title: document.title || "",
        text: (document.body ? document.body.innerText : "").slice(0, 32000),
      }),
    });

    const cfg = await getConfig();
    const apiBase = cfg.apiBase.replace(/\/+$/, "");
    els.statusLine.textContent = "Streaming live claim audit from LiveVerify Cloud...";

    const resp = await fetch(`${apiBase}/api/v1/verify/stream`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        url: activeTab.url,
        page_title: domCapture?.title || activeTab.title || "",
        raw_content: domCapture?.text || "",
        max_claims: 6,
        check_history: true,
        check_external_web: true,
        llm_provider: cfg.provider,
      }),
    });

    if (!resp.ok || !resp.body) {
      throw new Error(`Server returned HTTP ${resp.status}`);
    }

    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buf = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      const blocks = buf.split("\n\n");
      buf = blocks.pop() || "";

      for (const block of blocks) {
        let ev = "message";
        const dataLines = [];
        for (const line of block.split("\n")) {
          if (line.startsWith("event:")) ev = line.slice(6).trim();
          else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
        }
        if (!dataLines.length) continue;
        const data = JSON.parse(dataLines.join("\n"));

        if (ev === "claims_extracted") {
          els.statusLine.textContent = `Found ${data.count} concrete claim(s) — checking past snapshots & external web...`;
          (data.claims || []).forEach((c) => claimsMap.set(c.id, { claim: c }));
          renderClaims();
        } else if (ev === "claim_verified") {
          claimsMap.set(data.claim.id, data);
          renderClaims();
          highlightClaimOnPage(activeTab.id, data);
        } else if (ev === "report_complete") {
          els.statusLine.classList.add("hidden");
          els.summaryCard.classList.remove("hidden");
          els.statusBadge.textContent = STATUS_LABEL[data.overall_status] || String(data.overall_status).toUpperCase();
          els.statusBadge.className = `status-pill s-${data.overall_status}`;
          els.statusHeadline.textContent = data.status_headline;
          els.execSummary.textContent = data.executive_summary;
          els.openFullReport.href = `${apiBase}/?report=${encodeURIComponent(data.report_id)}`;
          els.openFullReport.classList.remove("hidden");
        } else if (ev === "error") {
          throw new Error(data.message || "Verification error");
        }
      }
    }
  } catch (err) {
    els.statusLine.classList.add("hidden");
    els.errorLine.classList.remove("hidden");
    els.errorLine.textContent = err.message || "Failed to audit page.";
  } finally {
    els.scanPageBtn.disabled = false;
  }
});

init();
