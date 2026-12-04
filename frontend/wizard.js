const $ = (id) => document.getElementById(id);
const panes = [...document.querySelectorAll(".pane")];
const steps = [...document.querySelectorAll("[data-step]")];
const money = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });

const sitePages = [...document.querySelectorAll("[data-site-page]")];
const siteLinks = [...document.querySelectorAll(".site-nav a")];

function showSitePage(moveFocus = false) {
  const page = sitePages.find((item) => "#" + item.id === location.hash) || sitePages[0];
  for (const item of sitePages) item.hidden = item !== page;
  for (const link of siteLinks) {
    if (link.hash === "#" + page.id) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  if (moveFocus) {
    if (page === sitePages[0]) focusHeading();
    else page.querySelector("h1").focus({ preventScroll: true });
    window.scrollTo(0, 0);
  }
}

let currentStep = 0;
let brief;
let session;
let currentRun;
let stream;
let pollTimer;
let pendingTimer;

showSitePage();
window.addEventListener("hashchange", () => showSitePage(true));

const STAGE_HINTS = {
  brief: [
    [0, "Analyzing your task & traffic profile with Kimi K3.1 Pro…"],
    [4, "Designing strict Input → Output schema & 3 sample pairs…"],
    [10, "Running quality checks on examples…"],
  ],
  approve: [
    [0, "Matching base SLMs & Verda GPUs to your budget…"],
    [5, "Calculating CREEM splits (Verda · Boat · VerdaForge) & monthly plans…"],
    [11, "Finalizing 3 fixed-price quotes…"],
  ],
  chat: [
    [0, "Updating examples & plan with Kimi K3.1 Pro…"],
    [6, "Regenerating refined Input → Output pairs…"],
  ],
  checkout: [[0, "Creating CREEM checkout & attaching 3-way revenue split…"]],
  verify: [[0, "Checking payment status with CREEM…"]],
  train: [[0, "Starting strict real-data curation & acquiring Verda GPU…"]],
  deploy: [[0, "Provisioning Verda Serverless vLLM container & API key…"]],
  subscribe: [[0, "Creating recurring monthly CREEM subscription & split…"]],
};

function rememberSession(id) {
  try {
    sessionStorage.setItem("vf.wizard.session", id);
    for (const checkout of [session.checkout_id, session.subscription_checkout_id]) {
      if (checkout) localStorage.setItem("vf.checkout." + checkout, id);
    }
  } catch { /* URL still works. */ }
}

function readBrief() {
  return {
    task: $("task").value.trim(),
    equipment: $("equipment").value.trim(),
    inferenceBudget: $("inference-budget").value,
    requestsPerDay: $("requests-per-day").value,
    trainingFile: $("training-data").files[0],
  };
}

function briefChanged() {
  const draft = readBrief();
  return Object.keys(draft).some((field) => draft[field] !== brief?.[field]);
}

function selectedOption() {
  if (!session?.options?.length) return null;
  return (
    session.options.find((o) => o.option_id === session.selected_option_id) ||
    session.options.find((o) => o.recommended)
  );
}

function updateNavigation() {
  const reached =
    session?.checkout_status === "completed"
      ? 3
      : session?.options?.length
        ? 2
        : brief
          ? 1
          : 0;
  steps.forEach((button, index) => {
    button.disabled = index > reached || (currentStep === 0 && index > 0 && briefChanged());
    if (index === currentStep) button.setAttribute("aria-current", "step");
    else button.removeAttribute("aria-current");
  });
}

function goTo(step) {
  if (step === currentStep || steps[step].disabled) return;
  panes[currentStep].hidden = true;
  panes[step].style.setProperty("--slide-from", step > currentStep ? "20px" : "-20px");
  panes[step].hidden = false;
  currentStep = step;
  updateNavigation();
  if (!$("train-model").inert) {
    focusHeading();
    window.scrollTo(0, 0);
  }
}

function showError(area, message = "") {
  const error = $(`${area}-error`);
  if (!error) return;
  error.textContent = message;
  error.hidden = !message;
}

function addMessage(text, fromUser = false) {
  const bubble = document.createElement("p");
  bubble.classList.toggle("user", fromUser);
  bubble.textContent = text;
  $("chat").append(bubble);
}

function focusHeading() {
  const heading =
    currentStep === 2 && !$("checkout-view").hidden
      ? $("checkout-title")
      : panes[currentStep].querySelector("h1");
  heading?.focus({ preventScroll: true });
}

function toggleEdits(open) {
  $("chat-form").hidden = !open;
  $("revise").setAttribute("aria-expanded", String(open));
  $("revise").textContent = open ? "Cancel edits" : "Write edits";
  if (open) $("answer").focus();
}

function startPendingBanner(hintKey, fallbackText) {
  clearInterval(pendingTimer);
  const hints = STAGE_HINTS[hintKey] || [[0, fallbackText || "Working…"]];
  const started = Date.now();
  const tick = () => {
    const sec = Math.floor((Date.now() - started) / 1000);
    let label = hints[0][1];
    for (const [atSec, text] of hints) {
      if (sec >= atSec) label = text;
    }
    $("pending-text").textContent = label;
    $("pending-elapsed").textContent = `${sec}s`;
  };
  tick();
  $("pending-banner").hidden = false;
  pendingTimer = setInterval(tick, 500);
}

function stopPendingBanner() {
  clearInterval(pendingTimer);
  $("pending-banner").hidden = true;
}

const apiOrigin = document.querySelector('meta[name="api-origin"]')?.content || location.origin;
const apiUrl = (path) => new URL(path, apiOrigin).href;

async function request(path, body, options = {}) {
  const response = await fetch(
    apiUrl("/api/v1/" + path),
    body === undefined
      ? options
      : {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        },
  );
  const text = await response.text();
  let result = {};
  try {
    result = text ? JSON.parse(text) : {};
  } catch {
    result = { detail: text };
  }
  if (!response.ok) {
    const detail = Array.isArray(result.detail)
      ? result.detail.map((item) => item.msg).join(". ")
      : result.detail;
    throw new Error(detail || response.statusText);
  }
  return result;
}

const sessionPath = () => "sessions/" + encodeURIComponent(session.session_id);

async function action(area, work, button, hintKey) {
  const wizard = $("train-model");
  const previousStep = currentStep;
  if (wizard.inert) return;
  const originalLabel = button ? [...button.childNodes] : null;
  const loadingLabel = button?.dataset?.loading || "Working…";
  if (button) {
    button.disabled = true;
    button.textContent = loadingLabel;
    $("action-status").textContent = loadingLabel;
  }
  startPendingBanner(hintKey, loadingLabel);
  wizard.inert = true;
  wizard.setAttribute("aria-busy", "true");
  showError(area);
  try {
    await work();
  } catch (error) {
    showError(area, error.message);
  } finally {
    stopPendingBanner();
    if (button && originalLabel) {
      button.replaceChildren(...originalLabel);
      button.disabled = false;
      $("action-status").textContent = "";
    }
    wizard.inert = false;
    wizard.removeAttribute("aria-busy");
    if (currentStep !== previousStep && !wizard.hidden) {
      focusHeading();
      window.scrollTo(0, 0);
    }
  }
}

function showExamples() {
  $("examples").replaceChildren(
    ...(session.sample_io_pairs || []).map(({ input_text: input, output_text: output }, index) => {
      const row = document.createElement("article");
      row.className = "example";
      const title = document.createElement("h2");
      title.className = "example-title";
      title.textContent = `Example ${index + 1}`;
      row.append(title);
      for (const [label, value] of [
        ["Input", input],
        ["Output", output],
      ]) {
        const field = document.createElement("div");
        const heading = document.createElement("h3");
        heading.textContent = label;
        const text = document.createElement(label === "Output" ? "pre" : "p");
        text.textContent = value;
        if (label === "Output" && /^\s*[\[{]/.test(value)) {
          try {
            text.textContent = JSON.stringify(JSON.parse(value), null, 2);
          } catch { /* Keep plain text and partial JSON as supplied. */ }
        }
        field.append(heading, text);
        row.append(field);
      }
      return row;
    }),
  );
}

function showCheckout(open) {
  $("tiers-view").hidden = open;
  $("checkout-view").hidden = !open;
  if (currentStep === 2) focusHeading();
}

function renderSplitCard(option) {
  const box = $("split-card");
  if (!option?.pricing?.upfront_split) {
    box.hidden = true;
    return;
  }
  const sp = option.pricing.upfront_split;
  const splitBadge = session.creem_split_id ? ` · Split ID: ${session.creem_split_id}` : "";
  box.hidden = false;
  box.innerHTML = "";
  const title = document.createElement("div");
  title.innerHTML = `<strong>Automatic CREEM 3-Account Revenue Split</strong><span class="subtle-line">${splitBadge}</span>`;
  const grid = document.createElement("div");
  grid.className = "split-grid";
  for (const [who, acct, usd, pct] of [
    ["Verda Compute", sp.verda_account, sp.verda_amount_usd, sp.verda_pct],
    ["Boat Cloud", sp.boat_account, sp.boat_amount_usd, sp.boat_pct],
    ["VerdaForge (Us)", sp.us_account, sp.us_amount_usd, sp.us_pct],
  ]) {
    const pill = document.createElement("div");
    pill.className = "split-pill";
    const top = document.createElement("span");
    top.textContent = `${who} (${pct}%)`;
    const val = document.createElement("strong");
    val.textContent = money.format(usd);
    const sub = document.createElement("span");
    sub.textContent = acct;
    pill.append(top, val, sub);
    grid.append(pill);
  }
  box.append(title, grid);
}

function chosenDelivery() {
  return $("delivery-choice").querySelector("input:checked").value;
}

function showTiers(options, picked = session.selected_option_id) {
  const dailyRequests = Number(brief?.requestsPerDay || session?.request?.usage?.requests_per_day || 1000);
  const hosted = chosenDelivery() === "hosted";
  const tierDescriptions = {
    lean: ["For simple, repeatable tasks with clear rules.", "Start with a small set of consistent examples."],
    balanced: ["For tasks with several rules and occasional edge cases.", "Include examples for each rule and common exceptions."],
    max_accuracy: ["For complex tasks with overlapping rules or varied inputs.", "Include a broader set of examples that covers unusual cases."],
  };
  $("plan-billing").textContent = hosted
    ? "$0 today. The first invoice after 30 days includes completed training and hosting. Later invoices cover hosting only."
    : "Pay once at checkout and download the trained weights.";
  $("tiers").replaceChildren(
    ...options.map((option) => {
      const label = document.createElement("label");
      label.className = "tier";
      const radio = document.createElement("input");
      radio.type = "radio";
      radio.name = "tier";
      radio.value = option.option_id;
      radio.checked = picked
        ? picked === option.option_id
        : option.recommended;

      const caption = document.createElement("div");
      const titleRow = document.createElement("div");
      titleRow.className = "tier-title";
      titleRow.textContent = option.label;
      if (option.recommended) {
        const rec = document.createElement("span");
        rec.className = "badge";
        rec.textContent = "Recommended";
        titleRow.append(rec);
      }

      const details = document.createElement("ul");
      details.className = "tier-details";
      const rate = option.request_price_usd;
      const estimate = Math.max(1, rate * dailyRequests * 30);
      const params = option.model_params_b;
      const model = option.model_id.split("/").pop();
      const specs = params > 0
        ? `${model} · ${params}B parameters · about ${Number((params * 2).toFixed(1))} GB`
        : model;
      for (const text of [
        specs,
        ...(tierDescriptions[option.option_id] || []),
        hosted ? `$${rate.toFixed(3)} per successful API request · estimated ${money.format(estimate)}/month at ${dailyRequests.toLocaleString()} requests/day ($1 monthly minimum)` : null,
      ].filter(Boolean)) {
        const item = document.createElement("li");
        item.textContent = text;
        details.append(item);
      }
      caption.append(titleRow, details);

      const priceCol = document.createElement("div");
      priceCol.className = "tier-price-col";
      const price = document.createElement("strong");
      price.textContent = money.format(option.pricing.fixed_customer_price_usd);
      const sub = document.createElement("small");
      sub.textContent = "one-time training";
      priceCol.append(price, sub);

      label.append(radio, caption, priceCol);
      return label;
    }),
  );
  showCheckout(false);
}

function renderMonthlyCard() {
  const option = selectedOption();
  if (!option || !session) return;
  const downloadOnly = session.delivery_mode === "download";
  $("monthly-sub-card").hidden = downloadOnly;
  $("deploy-verda").hidden = downloadOnly;
  if (downloadOnly) return;
  if (session.delivery_mode === "hosted") {
    const estimate = Math.max(1, session.request.usage.requests_per_day * 30 * option.request_price_usd);
    $("monthly-title").textContent = `Metered hosting · estimated ${money.format(estimate)}/month`;
    $("monthly-split-note").textContent = `$${option.request_price_usd.toFixed(3)} per successful request, $1 monthly minimum. API pauses at ${session.subscription_request_limit.toLocaleString()} requests per cycle.`;
    $("monthly-status-pill").textContent = session.subscription_status;
    $("deploy-verda").textContent = "Deploy hosted model";
    for (const id of ["step4-sub-link", "step4-sub-verify", "step4-sub-sandbox"]) $(id).hidden = true;
    return;
  }
  const monthlyUsd =
    session.subscription_monthly_usd ||
    option.pricing.monthly_subscription_price_usd;
  if (monthlyUsd == null) throw new Error("Missing hosting quote.");
  const estimated = session.request.usage.requests_per_day * 30;
  const limit = session.subscription_request_limit || estimated * 1.2;
  $("monthly-title").textContent = `Verda hosting · ${money.format(monthlyUsd)}/month`;
  $("monthly-split-note").textContent = `Estimated ${estimated.toLocaleString()} requests per month. API access pauses after ${limit.toLocaleString()} successful requests until the next paid billing period. No overage fees.`;
  const st = session.subscription_status || "none";
  $("monthly-status-pill").textContent =
    st === "active" ? "Active subscription" : st === "pending" ? "Checkout pending" : "Optional";
  $("deploy-verda").textContent = st === "active" ? "Deploy paid model" : `Host on Verda · ${money.format(monthlyUsd)}/month`;
  $("step4-sub-link").hidden = st !== "pending" || !session.subscription_checkout_url;
  $("step4-sub-link").href = session.subscription_checkout_url || "";
  $("step4-sub-verify").hidden = st !== "pending";
  $("step4-sub-sandbox").hidden = st !== "pending" || session.subscription_creem_mode !== "test_sandbox";
}

function renderDeployment(dep) {
  if (!dep) {
    $("deployment-card").hidden = true;
    return;
  }
  $("deployment-card").hidden = false;
  $("deploy-status-pill").textContent = dep.status || "deploying";
  $("deploy-api-url").textContent = dep.chat_completions_url;
  $("deploy-api-key").textContent = dep.api_key;
  $("deploy-console-link").href = dep.verda_console_url;
  $("deploy-curl").textContent =
    `curl -X POST "${dep.chat_completions_url}" \\\n` +
    `  -H "Authorization: Bearer ${dep.api_key}" \\\n` +
    `  -H "Content-Type: application/json" \\\n` +
    `  -d '{"model":"${dep.model_name}","messages":[{"role":"user","content":"Test sample request"}]}'`;
}

function renderSession() {
  rememberSession(session.session_id);
  showExamples();
  $("chat").replaceChildren();
  for (const turn of session.messages || []) addMessage(turn.content, turn.role === "user");
  $("consultation").hidden = !(session.messages || []).length;
  $("revise").hidden = Boolean(session.checkout_id && session.checkout_status === "completed");
  toggleEdits(false);

  if (session.delivery_mode) {
    $("delivery-choice").querySelector(`input[value="${session.delivery_mode}"]`).checked = true;
  }
  if (session.options?.length) showTiers(session.options);
  if (session.checkout_id) {
    const option = selectedOption();
    $("price").textContent = option ? money.format(option.pricing.fixed_customer_price_usd) : "";
    if (session.delivery_mode) {
      $("split-card").hidden = true;
      $("price").textContent = session.delivery_mode === "hosted"
        ? `$0 today. First invoice after 30 days: ${money.format(option.pricing.fixed_customer_price_usd)} for completed training plus hosting`
        : `${money.format(option.pricing.fixed_customer_price_usd)} one time`;
    } else {
      renderSplitCard(option);
    }
    $("creem-link").href = session.checkout_url || "";
    $("creem-link").hidden = session.checkout_status !== "pending" || !session.checkout_url;
    $("sandbox-pay").hidden =
      session.checkout_status !== "pending" || session.creem_mode !== "test_sandbox";
    $("sandbox").checked = session.creem_mode === "test_sandbox";

    const hasSub = !session.delivery_mode && Boolean(session.subscription_checkout_id);
    $("sub-checkout-box").hidden = !hasSub;
    if (hasSub) {
      $("sub-checkout-summary").textContent =
        session.subscription_status === "active"
          ? `Monthly hosting active (${money.format(session.subscription_monthly_usd)}/mo)`
          : `Monthly hosting subscription: ${money.format(session.subscription_monthly_usd)}/mo (${session.subscription_status})`;
      $("creem-sub-link").href = session.subscription_checkout_url || "";
      $("creem-sub-link").hidden = session.subscription_status !== "pending";
      $("sandbox-sub-pay").hidden =
        session.subscription_status !== "pending" || session.subscription_creem_mode !== "test_sandbox";
    }
    showCheckout(session.checkout_status !== "expired");
  }
  renderMonthlyCard();
  updateNavigation();
}

function showProgress(percent, label) {
  const clamped = Math.max(0, Math.min(100, Math.round(percent || 0)));
  $("progress").value = clamped;
  $("percent").textContent = `${clamped}%`;
  if (label && $("status-label").textContent !== label) {
    $("status-label").textContent = label;
  }
}

function appendLog(label) {
  if (!label) return;
  const logs = $("logs");
  if (logs.lastElementChild?.textContent !== label) {
    const entry = document.createElement("li");
    entry.textContent = label;
    logs.append(entry);
    logs.scrollTop = logs.scrollHeight;
  }
}

function applyRunState(run) {
  if (!run) return;
  currentRun = run;
  if (run.reused_warm_gpu) {
    $("warm-gpu-badge").hidden = false;
    $("warm-gpu-badge").textContent = "⚡ Warm GPU reused (skipped CUDA/PyTorch download)";
  }
  if (run.progress) {
    const label = run.progress.status_text || "Training";
    showProgress(run.progress.progress_pct, label);
    appendLog(label);
  }
  if (run.status === "failed") {
    stopWatchingRun();
    const reason =
      run.error_message ||
      run.attempts?.[run.attempts.length - 1]?.stop_reason ||
      run.progress?.status_text ||
      "Training failed.";
    showError("train", reason);
    $("train").hidden = Boolean(run.dataset || run.attempts?.length || run.total_accrued_verda_usd);
    $("train").textContent = "Retry data curation";
    $("train").disabled = false;
  } else if (run.status === "completed") {
    stopWatchingRun();
    showError("train");
    showProgress(100, run.progress?.status_text || "Training complete");
    $("train").hidden = true;
    $("delivery-panel").hidden = false;
    renderMonthlyCard();
    if (run.artifact_ready) {
      $("download-model").hidden = false;
      $("download-model").href = apiUrl(`/api/v1/runs/${encodeURIComponent(run.run_id)}/download`);
    } else {
      $("download-model").hidden = true;
    }
    if (run.deployment) renderDeployment(run.deployment);
  }
}

function stopWatchingRun() {
  stream?.close();
  stream = null;
  clearTimeout(pollTimer);
}

function watchRun(runId) {
  stopWatchingRun();
  const path = "/api/v1/runs/" + encodeURIComponent(runId);
  $("train").disabled = true;
  showError("train");

  const job = new EventSource(apiUrl(path + "/stream"));
  stream = job;

  const onRunSnapshot = (event) => applyRunState(JSON.parse(event.data));
  for (const name of ["run_snapshot", "run_complete", "run_failed"]) {
    job.addEventListener(name, onRunSnapshot);
  }
  job.addEventListener("progress", (event) => {
    const p = JSON.parse(event.data);
    showProgress(p.progress_pct, p.status_text || "Training");
    appendLog(p.status_text);
  });
  job.addEventListener("telemetry", (event) => {
    const data = JSON.parse(event.data);
    if (data.progress) {
      showProgress(data.progress.progress_pct, data.progress.status_text);
      appendLog(data.progress.status_text);
    }
  });
  job.addEventListener("artifacts_ready", (event) => {
    const data = JSON.parse(event.data);
    $("download-model").hidden = false;
    $("download-model").href = apiUrl(data.download_url || path + "/download");
  });

  job.addEventListener("error", () => showError("train", "Training progress connection interrupted."));
  job.addEventListener("open", () => showError("train"));

  async function pollRun() {
    try {
      const latest = await request("runs/" + encodeURIComponent(runId));
      if (stream === job) applyRunState(latest);
    } catch {
      // The stream and the next poll can still recover.
    } finally {
      if (stream === job) pollTimer = setTimeout(pollRun, 3000);
    }
  }
  pollTimer = setTimeout(pollRun, 3000);

}

// Navigation & Copy Helpers
steps.forEach((button, index) => button.addEventListener("click", () => goTo(index)));
document.querySelectorAll("[data-back]").forEach((button) => {
  button.addEventListener("click", () => goTo(Number(button.dataset.back)));
});
for (const id of ["task", "equipment", "inference-budget", "requests-per-day", "training-data"]) {
  $(id).addEventListener("input", updateNavigation);
}
document.addEventListener("click", async (event) => {
  const copyBtn = event.target.closest("[data-copy]");
  if (!copyBtn) return;
  const target = $(copyBtn.dataset.copy);
  if (!target) return;
  try {
    await navigator.clipboard.writeText(target.textContent);
    const prev = copyBtn.textContent;
    copyBtn.textContent = "Copied!";
    setTimeout(() => (copyBtn.textContent = prev), 1500);
  } catch {
    /* ignore clipboard permissions */
  }
});

$("fill-demo").addEventListener("click", () => {
  $("task").value =
    "Classify e-commerce customer support emails about returns, damaged items, late deliveries, and chargebacks into strict JSON with intent, priority (low|medium|high|urgent), and recommended_action.";
  $("inference-budget").value = "35";
  $("requests-per-day").value = "2500";
  $("equipment").value = "None — host on Verda";
  updateNavigation();
});

// Step 1: Submit Brief
$("brief-form").addEventListener("submit", (event) => {
  event.preventDefault();
  action(
    "brief",
    async () => {
      if (briefChanged()) {
        const draft = readBrief();
        const seed = draft.trainingFile ? await draft.trainingFile.text() : null;
        if (seed && Array.from(seed).length > 1000000) {
          throw new Error("Training data exceeds the limit of one million characters.");
        }
        const saved = session?.request;
        session = await request("sessions", {
          prompt: draft.task,
          usage: {
            requests_per_day: Number(draft.requestsPerDay),
            inference_budget_usd_per_month: Number(draft.inferenceBudget),
            own_compute_notes: draft.equipment || "None — host on Verda",
          },
          seed_data: seed ?? (brief && !brief.trainingFile ? saved?.seed_data : null),
          seed_data_format: "auto",
        });
        stopWatchingRun();
        brief = draft;
        const url = new URL(location.href);
        url.search = new URLSearchParams({ session_id: session.session_id });
        history.replaceState(null, "", url);
        $("delivery-panel").hidden = true;
        $("deployment-card").hidden = true;
        $("train").hidden = false;
        $("train").disabled = false;
        $("train").textContent = "Train";
        $("logs").replaceChildren();
        $("answer").value = "";
        showProgress(0, "Ready to train");
        for (const area of ["consult", "payment", "train"]) showError(area);
        renderSession();
      }
      goTo(1);
    },
    $("continue-brief"),
    "brief",
  );
});

// Step 2: Consult & Confirm
$("chat-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const message = $("answer").value.trim();
  if (!message) return;
  action(
    "consult",
    async () => {
      session = await request(sessionPath() + "/chat", { message });
      $("answer").value = "";
      renderSession();
    },
    $("regenerate"),
    "chat",
  );
});
$("answer").addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    $("chat-form").requestSubmit();
  }
});
$("revise").addEventListener("click", () => toggleEdits($("chat-form").hidden));
$("approve").addEventListener("click", () =>
  action(
    "consult",
    async () => {
      if (!session.options?.length) session = await request(sessionPath() + "/confirm-io", {});
      renderSession();
      goTo(2);
    },
    $("approve"),
    "approve",
  ),
);

$("delivery-choice").addEventListener("change", () => {
  const picked = $("tiers").querySelector("input:checked")?.value;
  showTiers(session.options, picked);
});

// Step 3: Checkout, Sandbox Confirm & Payment Verification
$("open-checkout").addEventListener("click", () =>
  action(
    "payment",
    async () => {
      if (session.checkout_status === "completed") return goTo(3);
      const picked = $("tiers").querySelector("input:checked")?.value;
      if (!picked) throw new Error("Choose a plan to continue.");
      const sandbox = $("sandbox").checked;
      if (
        session.checkout_status !== "pending" ||
        picked !== session.selected_option_id ||
        chosenDelivery() !== session.delivery_mode ||
        sandbox !== (session.creem_mode === "test_sandbox")
      ) {
        session = await request(sessionPath() + "/checkout", {
          option_id: picked,
          delivery_mode: chosenDelivery(),
          use_test_sandbox: sandbox,
        });
      }
      if (session.delivery_mode !== chosenDelivery() || session.selected_option_id !== picked) {
        throw new Error("Checkout could not confirm your delivery choice. Please try again.");
      }
      if (!session.checkout_url) throw new Error("Creem did not return a checkout link. Please try again.");
      rememberSession(session.session_id);
      location.assign(session.checkout_url);
    },
    $("open-checkout"),
    "checkout",
  ),
);
$("back-to-tiers").addEventListener("click", () => showCheckout(false));

async function verifyPayment() {
  session = await request(sessionPath() + "/checkout/status");
  renderSession();
  if (session.checkout_status === "completed") {
    goTo(3);
    await startOrResumeTraining();
  } else {
    showError(
      "payment",
      session.checkout_status === "expired"
        ? "Checkout expired. Choose a plan to open a new checkout."
        : "Payment is still pending. Complete checkout in Creem, then check again.",
    );
  }
}

$("payment-form").addEventListener("submit", (event) => {
  event.preventDefault();
  action("payment", verifyPayment, $("pay"), "verify");
});

$("sandbox-pay").addEventListener("click", () =>
  action(
    "payment",
    async () => {
      session = await request(sessionPath() + "/sandbox-confirm?kind=training", {});
      renderSession();
      if (session.checkout_status === "completed") {
        goTo(3);
        await startOrResumeTraining();
      }
    },
    $("sandbox-pay"),
    "verify",
  ),
);

$("sandbox-sub-pay").addEventListener("click", () =>
  action(
    "payment",
    async () => {
      session = await request(sessionPath() + "/sandbox-confirm?kind=subscription", {});
      renderSession();
    },
    $("sandbox-sub-pay"),
    "verify",
  ),
);

// Step 4: Train, Push to Verda, and Monthly Subscription
async function startOrResumeTraining(retryRunId = null) {
  $("train").hidden = true;
  showError("train");
  try {
    if (!session.run_id || retryRunId) {
      showProgress(0, "Starting training…");
      const query = retryRunId ? "?retry_failed_run=" + encodeURIComponent(retryRunId) : "";
      const run = await request(sessionPath() + "/start" + query, {});
      session.run_id = run.run_id;
      applyRunState(run);
    }
    watchRun(session.run_id);
  } catch (error) {
    showProgress(0, "Could not start training");
    showError("train", error.message);
    $("train").textContent = "Retry start";
    $("train").disabled = false;
    $("train").hidden = false;
  }
}

$("train").addEventListener("click", () => startOrResumeTraining(
  currentRun?.status === "failed" ? currentRun.run_id : null
));

async function deployPaidModel(runId) {
  let dep = await request(`runs/${encodeURIComponent(runId)}/deploy`, {
    min_replicas: 0, max_replicas: 2, is_spot: true,
  });
  renderDeployment(dep);
  for (let poll = 0; dep.status === "deploying" && poll < 90; poll++) {
    await new Promise(resolve => setTimeout(resolve, 5000));
    dep = await request("deployments/" + encodeURIComponent(dep.deployment_id));
    renderDeployment(dep);
    if (dep.error) throw new Error(dep.error);
  }
  if (dep.status !== "healthy") throw new Error("The hosted model is still starting. Check deployment again.");
}

$("deploy-verda").addEventListener("click", () =>
  action(
    "train",
    async () => {
      const runId = currentRun?.run_id || session?.run_id;
      if (!runId) throw new Error("Train a model before deploying to Verda.");
      if (session.delivery_mode !== "hosted" && session.subscription_status !== "active") {
        session = await request(sessionPath() + "/subscribe", {option_id: session.selected_option_id});
        rememberSession(session.session_id);
        renderMonthlyCard();
        if (session.subscription_status !== "active") {
          if (session.subscription_checkout_url) location.assign(session.subscription_checkout_url);
          return;
        }
      }
      await deployPaidModel(runId);
    },
    $("deploy-verda"),
    "deploy",
  ),
);

$("step4-sub-verify").addEventListener("click", () =>
  action(
    "train",
    async () => {
      session = await request(sessionPath() + "/subscribe/status");
      renderMonthlyCard();
    },
    $("step4-sub-verify"),
    "verify",
  ),
);

$("step4-sub-sandbox").addEventListener("click", () =>
  action(
    "train",
    async () => {
      session = await request(sessionPath() + "/sandbox-confirm?kind=subscription", {});
      renderMonthlyCard();
    },
    $("step4-sub-sandbox"),
    "verify",
  ),
);

// Provider status is optional. A slow provider must never delay checkout recovery.
(async function loadWarmStatus() {
  try {
    const st = await request("status");
    if (st.warm_gpu_worker?.env_ready) {
      $("warm-gpu-badge").hidden = false;
      $("warm-gpu-badge").textContent = `⚡ Warm ${st.warm_gpu_worker.gpu_code} ready`;
    }
  } catch {
    /* ignore initial status error */
  }

})();

(async function restoreSession() {
  const params = new URLSearchParams(location.search);
  let id = params.get("session_id");
  if (!id) {
    try {
      id = params.has("checkout_id")
        ? localStorage.getItem("vf.checkout." + params.get("checkout_id"))
        : sessionStorage.getItem("vf.wizard.session");
    } catch { /* Optional. */ }
  }
  if (id) {
    await action(
      "brief",
      async () => {
        const path = "sessions/" + encodeURIComponent(id);
        const returningFromTrainingCheckout = params.has("paid") && !params.has("sub_paid");
        const readSession = (endpoint) => request(endpoint, undefined, {
          cache: "no-store", signal: AbortSignal.timeout(15000),
        });
        if (returningFromTrainingCheckout) {
          try {
            session = await readSession(path + "/checkout/status");
          } catch {
            // Recover the saved plan even if the payment provider is temporarily unavailable.
            session = await readSession(path);
          }
        } else {
          session = await readSession(path);
        }
        const resumeUrl = new URL(location.href);
        resumeUrl.search = new URLSearchParams({session_id: id});
        if (returningFromTrainingCheckout && !session.run_id) resumeUrl.searchParams.set("paid", "1");
        if (params.has("sub_paid")) resumeUrl.searchParams.set("sub_paid", "1");
        history.replaceState(null, "", resumeUrl);
        $("task").value = session.request.prompt;
        $("equipment").value = session.request.usage.own_compute_notes;
        $("requests-per-day").value = session.request.usage.requests_per_day;
        $("inference-budget").value = session.request.usage.inference_budget_usd_per_month ?? "50";
        brief = readBrief();
        renderSession();
        goTo(session.checkout_status === "completed" ? 3 : session.options?.length ? 2 : 1);
        document.documentElement.classList.remove("restoring-session");
        if (session.run_id || (returningFromTrainingCheckout && session.checkout_status === "completed")) {
          await startOrResumeTraining();
        } else if (session.checkout_status === "pending") {
          try {
            await verifyPayment();
            for (let attempt = 0; returningFromTrainingCheckout && session.checkout_status === "pending" && attempt < 8; attempt++) {
              await new Promise(resolve => setTimeout(resolve, 2000));
              await verifyPayment();
            }
          } catch (error) {
            showError("payment", error.message);
          }
        }
        if (session.run_id && params.has("sub_paid")) {
          try {
            session = await request(sessionPath() + "/subscribe/status");
            renderMonthlyCard();
            if (session.subscription_status === "active") {
              await deployPaidModel(session.run_id);
              resumeUrl.searchParams.delete("sub_paid");
              history.replaceState(null, "", resumeUrl);
            }
          } catch (error) {
            showError("train", error.message);
          }
        }
      },
      null,
      "verify",
    );
  }
  document.documentElement.classList.remove("restoring-session");
})();
