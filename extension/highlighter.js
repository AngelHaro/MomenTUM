/* LiveVerify In-Page Claim Highlighter (injected on demand via chrome.scripting) */

(() => {
  if (window.__liveVerifyHighlighterLoaded) return;
  window.__liveVerifyHighlighterLoaded = true;

  const STYLE_ID = "liveverify-highlight-styles";

  function ensureStyles() {
    if (document.getElementById(STYLE_ID)) return;
    const style = document.createElement("style");
    style.id = STYLE_ID;
    style.textContent = `
      mark.lv-hl {
        padding: 1px 4px;
        border-radius: 4px;
        color: inherit !important;
        cursor: pointer;
        position: relative;
        transition: box-shadow 0.2s ease, outline 0.2s ease;
      }
      mark.lv-hl-false {
        background: rgba(244, 63, 94, 0.28) !important;
        border-bottom: 2px solid #f43f5e !important;
      }
      mark.lv-hl-misleading {
        background: rgba(251, 146, 60, 0.30) !important;
        border-bottom: 2px solid #f97316 !important;
      }
      mark.lv-hl-changed_silently {
        background: rgba(192, 132, 252, 0.28) !important;
        border-bottom: 2px solid #a855f7 !important;
      }
      mark.lv-hl-mixed {
        background: rgba(245, 158, 11, 0.26) !important;
        border-bottom: 2px solid #f59e0b !important;
      }
      mark.lv-hl-verified, mark.lv-hl-mostly_true {
        background: rgba(16, 185, 129, 0.22) !important;
        border-bottom: 2px solid #10b981 !important;
      }
      mark.lv-hl-unverified {
        background: rgba(148, 163, 184, 0.22) !important;
        border-bottom: 2px dashed #94a3b8 !important;
      }
      mark.lv-hl-pulse {
        outline: 3px solid #38bdf8 !important;
        box-shadow: 0 0 18px rgba(56, 189, 248, 0.65) !important;
      }
      span.lv-inline-tag {
        display: inline-block;
        margin-left: 5px;
        padding: 1px 6px;
        border-radius: 999px;
        font-family: -apple-system, BlinkMacSystemFont, "Inter", monospace !important;
        font-size: 10px !important;
        font-weight: 700 !important;
        line-height: 1.4 !important;
        letter-spacing: 0.04em !important;
        vertical-align: middle;
        color: #080b12 !important;
        background: #38bdf8 !important;
        user-select: none;
      }
      span.lv-tag-false { background: #fb7185 !important; color: #080b12 !important; }
      span.lv-tag-misleading { background: #fdba74 !important; color: #080b12 !important; }
      span.lv-tag-changed_silently { background: #d8b4fe !important; color: #080b12 !important; }
      span.lv-tag-mixed { background: #fcd34d !important; color: #080b12 !important; }
      span.lv-tag-verified, span.lv-tag-mostly_true { background: #6ee7b7 !important; color: #080b12 !important; }
      span.lv-tag-unverified { background: #cbd5e1 !important; color: #080b12 !important; }
      #lv-floating-tooltip {
        position: fixed;
        z-index: 2147483647;
        max-width: 340px;
        background: #0b0f1a;
        color: #eef2ff;
        border: 1px solid rgba(148, 163, 184, 0.35);
        border-radius: 10px;
        padding: 10px 12px;
        font-family: -apple-system, BlinkMacSystemFont, "Inter", sans-serif;
        font-size: 12px;
        line-height: 1.45;
        box-shadow: 0 12px 32px rgba(0, 0, 0, 0.55);
        pointer-events: none;
        display: none;
      }
      #lv-floating-tooltip .lv-tt-head {
        font-weight: 800;
        font-size: 11px;
        text-transform: uppercase;
        letter-spacing: 0.05em;
        margin-bottom: 4px;
        color: #38bdf8;
      }
      #lv-floating-tooltip .lv-tt-delta {
        margin: 5px 0;
        padding: 5px 7px;
        border-radius: 6px;
        background: rgba(251, 146, 60, 0.16);
        color: #fed7aa;
        font-family: monospace;
        font-size: 11px;
      }
    `;
    document.head.appendChild(style);
  }

  function ensureTooltip() {
    let tt = document.getElementById("lv-floating-tooltip");
    if (!tt) {
      tt = document.createElement("div");
      tt.id = "lv-floating-tooltip";
      document.body.appendChild(tt);
    }
    return tt;
  }

  function normalizeWs(s) {
    return String(s || "").replace(/\s+/g, " ").trim();
  }

  function buildSearchNeedles(quote) {
    const clean = normalizeWs(quote);
    if (!clean) return [];
    const needles = [clean];
    if (clean.length > 48) needles.push(clean.slice(0, 48));
    if (clean.length > 28) needles.push(clean.slice(0, 28));
    // Also try longest sentence/clause fragment
    const parts = clean.split(/[—–|•:\n,.]/).map((p) => p.trim()).filter((p) => p.length >= 14);
    parts.sort((a, b) => b.length - a.length);
    for (const p of parts.slice(0, 2)) needles.push(p);
    return needles;
  }

  function findBestTextNode(needles) {
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT, {
      acceptNode(node) {
        if (!node.nodeValue || node.nodeValue.trim().length < 8) return NodeFilter.FILTER_REJECT;
        const parent = node.parentElement;
        if (!parent) return NodeFilter.FILTER_REJECT;
        const tag = parent.tagName;
        if (["SCRIPT", "STYLE", "NOSCRIPT", "TEXTAREA", "INPUT", "MARK"].includes(tag)) {
          return NodeFilter.FILTER_REJECT;
        }
        if (parent.closest("#lv-floating-tooltip")) return NodeFilter.FILTER_REJECT;
        return NodeFilter.FILTER_ACCEPT;
      },
    });

    const nodes = [];
    let current;
    while ((current = walker.nextNode())) {
      nodes.push(current);
    }

    for (const needle of needles) {
      const lowerNeedle = needle.toLowerCase();
      for (const node of nodes) {
        const idx = node.nodeValue.toLowerCase().indexOf(lowerNeedle);
        if (idx !== -1) {
          return { node, start: idx, length: needle.length };
        }
      }
    }
    return null;
  }

  function verdictShortLabel(verdict) {
    const map = {
      false: "FALSE",
      misleading: "MISLEADING",
      changed_silently: "CHANGED",
      mixed: "MIXED",
      verified: "VERIFIED",
      mostly_true: "MOSTLY TRUE",
      unverified: "UNVERIFIED",
    };
    return map[verdict] || String(verdict || "").toUpperCase();
  }

  window.__liveVerifyHighlightClaim = (result) => {
    ensureStyles();
    const tt = ensureTooltip();
    const claim = result.claim || {};
    const claimId = claim.id || "";
    if (!claimId || document.querySelector(`mark.lv-hl[data-lv-claim-id="${claimId}"]`)) {
      return false;
    }

    const needles = buildSearchNeedles(claim.quote || "");
    const match = findBestTextNode(needles);
    if (!match) return false;

    const { node, start, length } = match;
    const verdict = result.verdict || "unverified";

    try {
      const range = document.createRange();
      range.setStart(node, start);
      range.setEnd(node, Math.min(node.nodeValue.length, start + length));

      const mark = document.createElement("mark");
      mark.className = `lv-hl lv-hl-${verdict}`;
      mark.dataset.lvClaimId = claimId;

      range.surroundContents(mark);

      const tag = document.createElement("span");
      tag.className = `lv-inline-tag lv-tag-${verdict}`;
      tag.textContent = verdictShortLabel(verdict);
      mark.appendChild(tag);

      const showTip = (e) => {
        tt.innerHTML = "";
        const head = document.createElement("div");
        head.className = "lv-tt-head";
        head.textContent = `LiveVerify • ${verdictShortLabel(verdict)} (${claim.category || "claim"})`;
        tt.appendChild(head);

        if (result.price_or_policy_delta) {
          const delta = document.createElement("div");
          delta.className = "lv-tt-delta";
          delta.textContent = result.price_or_policy_delta;
          tt.appendChild(delta);
        }

        const body = document.createElement("div");
        body.textContent = result.summary || "";
        tt.appendChild(body);

        tt.style.display = "block";
        const x = Math.min(window.innerWidth - 360, Math.max(12, e.clientX + 14));
        const y = Math.min(window.innerHeight - 180, Math.max(12, e.clientY + 14));
        tt.style.left = `${x}px`;
        tt.style.top = `${y}px`;
      };

      mark.addEventListener("mouseenter", showTip);
      mark.addEventListener("mousemove", showTip);
      mark.addEventListener("mouseleave", () => {
        tt.style.display = "none";
      });

      return true;
    } catch {
      return false;
    }
  };

  window.__liveVerifyScrollTo = (claimId) => {
    const el = document.querySelector(`mark.lv-hl[data-lv-claim-id="${claimId}"]`);
    if (!el) return false;
    el.scrollIntoView({ behavior: "smooth", block: "center" });
    el.classList.add("lv-hl-pulse");
    setTimeout(() => el.classList.remove("lv-hl-pulse"), 2000);
    return true;
  };

  window.__liveVerifyClearHighlights = () => {
    document.querySelectorAll("mark.lv-hl").forEach((mark) => {
      mark.querySelectorAll("span.lv-inline-tag").forEach((t) => t.remove());
      const parent = mark.parentNode;
      if (!parent) return;
      while (mark.firstChild) parent.insertBefore(mark.firstChild, mark);
      parent.removeChild(mark);
      parent.normalize();
    });
    const tt = document.getElementById("lv-floating-tooltip");
    if (tt) tt.style.display = "none";
  };
})();
