// intake: step 0 of the flow (#step-brief), a real form (#brief-form). Emits intake:submit; listens to the bus.
// It only manages the form; app.js owns the sliding between steps.
const DEMO = "Classify e-commerce customer support emails about returns, damaged items, late deliveries, and chargebacks into strict JSON with intent, priority (low|medium|high|urgent), and recommended_action.";
const TIERS = { starter: { usd: 50, name: "Starter", size: "Small" }, pro: { usd: 100, name: "Pro", size: "Medium" }, business: { usd: 200, name: "Business", size: "Large" } };
const MSG = {
  prompt: "Describe the task in at least 10 characters.",
  req: "Requests per day must be between 10 and 50,000,000.",
  inf: "The monthly budget can't be negative.",
};

// log-scale slider mapping: p 0..1000 -> $3..$1000
export function usdFromP(p) {
  const raw = 3 * (1000 / 3) ** (p / 1000);
  const v = raw < 100 ? Math.round(raw) : raw < 300 ? Math.round(raw / 5) * 5 : Math.round(raw / 10) * 10;
  return Math.min(1000, Math.max(3, v));
}
export function pFromUsd(usd) {
  const u = Math.min(1000, Math.max(3, usd));
  return Math.round((1000 * Math.log(u / 3)) / Math.log(1000 / 3));
}

export function init(root, core) {
  const $ = (id) => root.querySelector("#" + id);
  const echo = $("task-echo"), form = $("brief-form"), range = $("budget"), out = $("budget-out");
  const pick = $("training-data-pick"), fname = $("training-data-name"), fclear = $("training-data-clear");
  const more = $("intake-more"), req = $("requests-per-day"), inf = $("inference-budget"), file = $("training-data");
  const errEl = $("brief-error"), nudge = $("intake-nudge"), btn = $("continue-brief"), plan = $("intake-plan");
  const idleLabel = btn.textContent;

  let usd = 100;
  let busy = false;
  let testPrompt = null; // set by app.js in test mode: an empty use case falls back to this sample

  /* ---------- prompt echo ---------- */
  const grow = () => {
    echo.style.height = "auto";
    const cs = getComputedStyle(echo);
    const lh = parseFloat(cs.lineHeight) || 25;
    const max = Math.round(lh * 6 + parseFloat(cs.paddingTop) + parseFloat(cs.paddingBottom));
    const h = echo.scrollHeight;
    echo.style.height = Math.min(h, max) + "px";
    echo.classList.toggle("is-scroll", h > max);
  };
  const setPrompt = (v) => {
    echo.value = v;
    grow();
    if (v.trim().length >= 10) hideNudge();
  };
  const showNudge = () => {
    if (!nudge.hidden) return;
    nudge.classList.add("is-pre");
    nudge.hidden = false;
    requestAnimationFrame(() => requestAnimationFrame(() => nudge.classList.remove("is-pre")));
  };
  const hideNudge = () => {
    nudge.hidden = true;
    nudge.classList.remove("is-pre");
  };
  echo.addEventListener("input", () => {
    grow();
    if (echo.value.trim().length >= 10) hideNudge();
    clearError();
    core.emit("task:change", { value: echo.value, source: "intake" });
  });
  if (typeof ResizeObserver !== "undefined") {
    let w = 0;
    new ResizeObserver(() => {
      if (echo.clientWidth !== w) {
        w = echo.clientWidth;
        requestAnimationFrame(grow);
      }
    }).observe(echo);
  }

  /* ---------- budget ---------- */
  const paintBudget = () => {
    const p = Number(range.value);
    out.textContent = "$" + usd;
    range.setAttribute("aria-valuetext", "$" + usd);
    range.style.setProperty("--pf", String(p / 1000));
  };
  const setBudget = (v) => {
    usd = Math.min(1000, Math.max(3, Math.round(v)));
    range.value = String(pFromUsd(usd));
    paintBudget();
  };
  range.addEventListener("input", () => {
    usd = usdFromP(Number(range.value));
    paintBudget();
  });
  paintBudget();

  let chipHosting = null; // true/false while a tier chip from the pricing section is showing, else null
  const paintPlan = () => {
    const h = plan.querySelector("[data-plan-host]");
    h.textContent = chipHosting === null ? "" : chipHosting ? " · with hosting" : " · no hosting";
  };

  /* ---------- training data: English file control ---------- */
  const sizeOf = (n) => (n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(1)} KB` : `${(n / 1048576).toFixed(1)} MB`);
  const paintFile = () => {
    const f = file.files && file.files[0];
    fname.textContent = f ? `${f.name} · ${sizeOf(f.size)}` : "No file chosen";
    fname.classList.toggle("is-set", Boolean(f));
    fclear.hidden = !f;
  };
  pick.addEventListener("click", () => file.click());
  fclear.addEventListener("click", () => {
    file.value = "";
    paintFile();
    clearError();
    pick.focus({ preventScroll: true });
  });
  file.addEventListener("change", paintFile);
  paintFile();

  /* ---------- errors, busy ---------- */
  const clearError = () => {
    errEl.hidden = true;
    errEl.textContent = "";
    for (const el of [req, inf]) el.removeAttribute("aria-invalid");
  };
  const showError = (message, field) => {
    errEl.textContent = message;
    errEl.hidden = false;
    if (field) {
      if (more.contains(field)) more.open = true;
      field.setAttribute("aria-invalid", "true");
      field.focus({ preventScroll: true });
    }
  };
  for (const el of [req, inf, file, range]) {
    el.addEventListener("input", clearError);
    el.addEventListener("change", clearError);
  }
  core.on("intake:error", ({ message } = {}) => showError(String(message || "Something went wrong. Please try again.")));
  core.on("intake:busy", ({ busy: b } = {}) => {
    busy = !!b;
    btn.disabled = busy;
    form.setAttribute("aria-busy", String(busy));
    btn.textContent = busy ? btn.dataset.loading : idleLabel;
    if (busy) clearError();
  });

  /* ---------- plan chip ---------- */
  const showPlan = (t) => {
    plan.querySelector("[data-plan-name]").textContent = t.name;
    plan.querySelector("[data-plan-size]").textContent = t.size;
    paintPlan();
    plan.hidden = false;
  };
  plan.querySelector("[data-plan-clear]").addEventListener("click", () => {
    plan.hidden = true;
    chipHosting = null;
    paintPlan();
    range.focus({ preventScroll: true });
  });

  /* ---------- bus ---------- */
  core.on("demo:mode", ({ on, prompt } = {}) => {
    testPrompt = on ? String(prompt || "") : null;
  });
  // test mode: app.js reads the brief fields without validation to fast-forward the flow
  core.on("intake:collect", (box) => {
    const r = Number(req.value);
    const m = Number(inf.value);
    box.detail = {
      prompt: echo.value.trim(),
      budgetUsd: usd,
      hosting: !plan.hidden ? chipHosting : null,
      requestsPerDay: req.value.trim() !== "" && Number.isInteger(r) && r >= 10 && r <= 50000000 ? r : null,
      inferenceBudget: inf.value.trim() !== "" && Number.isFinite(m) && m >= 0 ? m : null,
      file: file.files && file.files[0] ? file.files[0] : null,
    };
  });
  const focusTarget = () => (echo.value.trim().length < 10 ? echo : range);
  // app.js slides to this step on intake:focus / stage:open; focus once that has happened
  const focusSoon = (el) => setTimeout(() => el.focus({ preventScroll: true }), 0);
  core.on("task:change", ({ value, source } = {}) => {
    if (source === "intake") return;
    setPrompt(String(value ?? ""));
  });
  core.on("stage:open", ({ via } = {}) => {
    if (via !== "submit") return;
    if (echo.value.trim().length < 10) {
      showNudge();
      focusSoon(echo);
    } else {
      focusSoon(range);
    }
  });
  core.on("intake:focus", () => focusSoon(focusTarget()));
  core.on("pricing:choose", ({ tier, hosting } = {}) => {
    const t = TIERS[tier];
    if (!t) return;
    setBudget(t.usd);
    chipHosting = typeof hosting === "boolean" ? hosting : null;
    showPlan(t);
    core.emit("intake:focus", {});
  });
  core.on("intake:restore", (d = {}) => {
    if (typeof d.prompt === "string") {
      setPrompt(d.prompt);
      core.emit("task:change", { value: d.prompt, source: "intake" });
    }
    if (Number.isFinite(Number(d.budgetUsd)) && d.budgetUsd !== null) setBudget(Number(d.budgetUsd));
    chipHosting = null;
    paintPlan();
    req.value = d.requestsPerDay != null ? String(d.requestsPerDay) : "";
    inf.value = d.inferenceBudget != null ? String(d.inferenceBudget) : "";
    if (req.value || inf.value) more.open = true;
    clearError();
  });

  /* ---------- demo ---------- */
  $("fill-demo").addEventListener("click", () => {
    setPrompt(DEMO);
    core.emit("task:change", { value: DEMO, source: "intake" });
    setBudget(100);
    chipHosting = null;
    paintPlan();
    req.value = "2500";
    inf.value = "35";
    more.open = true;
    clearError();
  });

  /* ---------- submit ---------- */
  form.addEventListener("submit", (ev) => {
    ev.preventDefault();
    if (busy) return;
    clearError();
    let prompt = echo.value.trim();
    if (prompt.length < 10 && testPrompt) {
      prompt = testPrompt; // test mode never blocks on an empty use case
      setPrompt(prompt);
      core.emit("task:change", { value: prompt, source: "intake" });
    }
    if (prompt.length < 10) {
      showNudge();
      echo.focus({ preventScroll: true });
      return;
    }
    let requestsPerDay = null;
    if (req.value.trim() !== "" || req.validity.badInput) {
      const n = Number(req.value);
      if (req.validity.badInput || !Number.isInteger(n) || n < 10 || n > 50000000) return showError(MSG.req, req);
      requestsPerDay = n;
    }
    let inferenceBudget = null;
    if (inf.value.trim() !== "" || inf.validity.badInput) {
      const n = Number(inf.value);
      if (inf.validity.badInput || !Number.isFinite(n) || n < 0) return showError(MSG.inf, inf);
      inferenceBudget = n;
    }
    hideNudge();
    core.emit("intake:submit", {
      prompt,
      budgetUsd: usd,
      hosting: !plan.hidden ? chipHosting : null,
      requestsPerDay,
      inferenceBudget,
      file: file.files && file.files[0] ? file.files[0] : null,
    });
  });
}
