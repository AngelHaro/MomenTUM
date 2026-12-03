const $ = (id) => document.getElementById(id);
const panes = [...document.querySelectorAll(".pane")];
const steps = [...document.querySelectorAll("[data-step]")];
const money = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });

let currentStep = 0;
let brief;
let session;
let stream;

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

function updateNavigation() {
  const reached = session?.checkout_status === "completed" ? 3 : session?.options.length ? 2 : brief ? 1 : 0;
  steps.forEach((button, index) => {
    button.disabled = index > reached || (currentStep === 0 && index > 0 && briefChanged());
    if (index === currentStep) button.setAttribute("aria-current", "step");
    else button.removeAttribute("aria-current");
  });
}

function goTo(step) {
  if (step === currentStep || steps[step].disabled) return;
  panes[currentStep].hidden = true;
  panes[step].style.setProperty("--slide-from", step > currentStep ? "24px" : "-24px");
  panes[step].hidden = false;
  currentStep = step;
  updateNavigation();
  focusHeading();
}

function showError(area, message = "") {
  const error = $(`${area}-error`);
  error.textContent = message;
  error.hidden = !message;
}

function addMessage(text, fromUser = false) {
  const bubble = document.createElement("p");
  bubble.classList.toggle("user", fromUser);
  bubble.textContent = text;
  $("chat").append(bubble);
  $("chat").scrollTop = $("chat").scrollHeight;
}

function focusHeading() {
  const heading = currentStep === 2 && !$("checkout-view").hidden
    ? $("checkout-title")
    : panes[currentStep].querySelector("h1");
  heading.focus({ preventScroll: true });
}

function toggleEdits(open) {
  $("chat-form").hidden = !open;
  $("revise").setAttribute("aria-expanded", String(open));
  $("revise").textContent = open ? "Cancel edits" : "Write edits";
  if (open) $("answer").focus();
}

function showExamples() {
  $("examples").replaceChildren(...session.sample_io_pairs.map(({ input_text: input, output_text: output }, index) => {
    const row = document.createElement("article");
    row.className = "example";
    row.setAttribute("aria-label", `Example ${index + 1}`);
    for (const [label, value] of [["Input", input], ["Output", output]]) {
      const field = document.createElement("div");
      const heading = document.createElement("h2");
      heading.textContent = label;
      const text = document.createElement("p");
      text.textContent = value;
      field.append(heading, text);
      row.append(field);
    }
    return row;
  }));
}

function showCheckout(open) {
  $("tiers-view").hidden = open;
  $("checkout-view").hidden = !open;
  if (currentStep === 2) {
    const view = open ? $("checkout-view") : $("tiers-view");
    if (!matchMedia("(prefers-reduced-motion: reduce)").matches) {
      view.animate(
        [{ opacity: 0, transform: `translateX(${open ? 24 : -24}px)` }, { opacity: 1, transform: "translateX(0)" }],
        { duration: 200, easing: "ease-out" },
      );
    }
    focusHeading();
  }
}

function showTiers(options) {
  $("tiers").replaceChildren(...options.map((option) => {
    const label = document.createElement("label");
    label.className = "tier";
    const radio = document.createElement("input");
    radio.type = "radio";
    radio.name = "tier";
    radio.value = option.option_id;
    radio.checked = session.selected_option_id ? session.selected_option_id === option.option_id : option.recommended;
    const caption = document.createElement("div");
    caption.textContent = option.label;
    const details = document.createElement("ul");
    details.className = "tier-details";
    const dailyRequests = Number(brief.requestsPerDay);
    const monthlyCost = option.pricing.estimated_monthly_inference_usd;
    for (const text of [
      `Train ${option.model_id} on ${option.training_gpu}`,
      `Run on Verda: ~${money.format(monthlyCost)}/month at ${dailyRequests.toLocaleString("en-US")} requests/day`,
    ]) {
      const item = document.createElement("li");
      item.textContent = text;
      details.append(item);
    }
    caption.append(details);
    const price = document.createElement("strong");
    price.textContent = money.format(option.pricing.fixed_customer_price_usd);
    label.append(radio, caption, price);
    return label;
  }));
  showCheckout(false);
}

function showProgress(percent, label) {
  $("progress").value = percent;
  $("percent").textContent = `${percent}%`;
  if ($("status-label").textContent !== label) $("status-label").textContent = label;
}

steps.forEach((button, index) => button.addEventListener("click", () => goTo(index)));
document.querySelectorAll("[data-back]").forEach((button) => {
  button.addEventListener("click", () => goTo(Number(button.dataset.back)));
});
for (const id of ["task", "equipment", "inference-budget", "requests-per-day", "training-data"]) {
  $(id).addEventListener("input", updateNavigation);
}

async function request(path, body) {
  const response = await fetch('/api/v1/' + path, body === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const result = await response.json();
  if (!response.ok) {
    const detail = Array.isArray(result.detail)
      ? result.detail.map(item => item.msg).join(". ")
      : result.detail;
    throw new Error(detail || response.statusText);
  }
  return result;
}

const sessionPath = () => 'sessions/' + encodeURIComponent(session.session_id);

async function action(area, work, button) {
  const wizard = document.querySelector("main");
  if (wizard.inert) return;
  const originalLabel = button && [...button.childNodes];
  if (button) {
    button.disabled = true;
    button.textContent = button.dataset.loading;
    $("action-status").textContent = button.dataset.loading;
  }
  wizard.inert = true;
  wizard.setAttribute("aria-busy", "true");
  showError(area);
  try {
    await work();
  } catch (error) {
    showError(area, error.message);
  } finally {
    if (button) {
      button.replaceChildren(...originalLabel);
      button.disabled = false;
      $("action-status").textContent = "";
    }
    wizard.inert = false;
    wizard.removeAttribute("aria-busy");
    focusHeading();
  }
}

function renderSession() {
  showExamples();
  $("chat").replaceChildren();
  for (const turn of session.messages) addMessage(turn.content, turn.role === "user");
  $("chat").hidden = !session.messages.length;
  $("revise").hidden = Boolean(session.checkout_id);
  toggleEdits(false);
  if (session.options.length) showTiers(session.options);
  if (session.checkout_id) {
    const option = session.options.find(o => o.option_id === session.selected_option_id);
    $("price").textContent = option ? money.format(option.pricing.fixed_customer_price_usd) : "";
    $("creem-link").href = session.checkout_url || "";
    $("creem-link").hidden = session.checkout_status !== "pending" || !session.checkout_url;
    $("sandbox").checked = session.creem_mode === "test_sandbox";
    showCheckout(session.checkout_status !== "expired");
  }
  updateNavigation();
}

$("brief-form").addEventListener("submit", event => {
  event.preventDefault();
  action("brief", async () => {
    if (briefChanged()) {
      const draft = readBrief();
      const seed = draft.trainingFile ? await draft.trainingFile.text() : null;
      if (seed && Array.from(seed).length > 1000000) throw new Error("Training data exceeds the limit of one million characters.");
      // A file input cannot be restored after a page reload. Retain the saved seed on edits.
      const saved = session?.request;
      session = await request("sessions", {
        prompt: draft.task,
        usage: {
          requests_per_day: Number(draft.requestsPerDay),
          inference_budget_usd_per_month: Number(draft.inferenceBudget),
          own_compute_notes: draft.equipment,
        },
        seed_data: seed ?? (brief && !brief.trainingFile ? saved?.seed_data : null),
        seed_data_format: "auto",
      });
      stream?.close();
      brief = draft;
      const url = new URL(location.href);
      url.search = new URLSearchParams({ session_id: session.session_id });
      history.replaceState(null, "", url);
      $("delivery").hidden = true;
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
  }, $("brief-form").querySelector("button[type=submit]"));
});

$("chat-form").addEventListener("submit", event => {
  event.preventDefault();
  const message = $("answer").value.trim();
  if (!message) return;
  action("consult", async () => {
    session = await request(sessionPath() + "/chat", { message });
    $("answer").value = "";
    renderSession();
  });
});
$("answer").addEventListener("keydown", event => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    $("chat-form").requestSubmit();
  }
});
$("revise").addEventListener("click", () => toggleEdits($("chat-form").hidden));
$("approve").addEventListener("click", () => action("consult", async () => {
  if (!session.options.length) session = await request(sessionPath() + "/confirm-io", {});
  renderSession();
  goTo(2);
}));

$("open-checkout").addEventListener("click", () => action("payment", async () => {
  if (session.checkout_status === "completed") return goTo(3);
  const picked = $("tiers").querySelector("input:checked")?.value;
  if (!picked) throw new Error("Choose a plan to continue.");
  const sandbox = $("sandbox").checked;
  if (session.checkout_status !== "pending" || picked !== session.selected_option_id ||
      sandbox !== (session.creem_mode === "test_sandbox")) {
    session = await request(sessionPath() + "/checkout", { option_id: picked, use_test_sandbox: sandbox });
  }
  renderSession();
}, $("open-checkout")));
$("back-to-tiers").addEventListener("click", () => showCheckout(false));

async function verifyPayment() {
  session = await request(sessionPath() + "/checkout/status");
  renderSession();
  if (session.checkout_status === "completed") {
    goTo(3);
    if (session.run_id) watchRun(session.run_id);
  } else {
    showError("payment", session.checkout_status === "expired"
      ? "Checkout expired. Choose a plan to open a new checkout."
      : "Payment is still pending. Complete checkout in Creem, then check again.");
  }
}
$("payment-form").addEventListener("submit", event => {
  event.preventDefault();
  action("payment", verifyPayment);
});

function updateProgress(progress) {
  const label = progress.status_text || "Training";
  showProgress(Math.round(progress.progress_pct || 0), label);
  const logs = $("logs");
  if (logs.lastElementChild?.textContent !== label) {
    const entry = document.createElement("li");
    entry.textContent = label;
    logs.append(entry);
    logs.scrollTop = logs.scrollHeight;
  }
}

function watchRun(runId) {
  stream?.close();
  const path = '/api/v1/runs/' + encodeURIComponent(runId);
  const job = new EventSource(path + '/stream');
  stream = job;
  $("train").disabled = true;
  function snapshot(event) {
    const run = JSON.parse(event.data);
    updateProgress(run.progress);
    if (run.status === "failed") {
      job.close();
      showError("train", run.error_message || "Training failed.");
      $("train").textContent = "Try again";
      $("train").disabled = false;
    } else if (run.status === "completed") {
      job.close();
      showProgress(100, "Training complete");
      $("train").hidden = true;
      $("delivery").hidden = !run.artifact_ready;
      if (run.artifact_ready) $("download-model").href = path + "/download";
      else showError("train", "Training finished without a downloadable model.");
    }
  }
  for (const name of ["run_snapshot", "run_complete", "run_failed"]) job.addEventListener(name, snapshot);
  job.addEventListener("progress", event => updateProgress(JSON.parse(event.data)));
  job.onopen = () => showError("train");
  job.onerror = () => showError("train", "Training updates disconnected. Reconnecting…");
}

$("train").addEventListener("click", () => action("train", async () => {
  const run = await request(sessionPath() + "/start", {});
  session.run_id = run.run_id;
  $("logs").replaceChildren();
  showProgress(0, "Starting training");
  watchRun(run.run_id);
}));

const params = new URLSearchParams(location.search);
if (params.get("session_id")) {
  await action("brief", async () => {
    session = await request("sessions/" + encodeURIComponent(params.get("session_id")));
    $("task").value = session.request.prompt;
    $("equipment").value = session.request.usage.own_compute_notes;
    $("requests-per-day").value = session.request.usage.requests_per_day;
    $("inference-budget").value = session.request.usage.inference_budget_usd_per_month ?? "";
    brief = readBrief();
    renderSession();
    goTo(session.checkout_status === "completed" ? 3 : session.options.length ? 2 : 1);
    if (session.run_id) watchRun(session.run_id);
    else if (session.checkout_status === "pending" && params.has("paid")) {
      try { await verifyPayment(); } catch (error) { showError("payment", error.message); }
    }
  });
}
