// MomenTUM step flow (#flow): slides 0-5 in one horizontal track, driven by the `intake:submit` bus event.
// Port of frontend/wizard.js: same API calls, same flow. Owns the sliding (translateX, inert, step indicator).
// API origin: same origin, or <meta name="api-origin"> when the page is served elsewhere (Cloudflare Pages).
export function init(root, core) {
  // Test mode: every step can be clicked through on sample data, with no backend. Never on by default.
  const flagWindow = window.MOMENTUM_DEMO === true;
  const TEST = flagWindow || location.hash === "#demo" || new URLSearchParams(location.search).get("demo") === "1";
  let demo = null; // the fake backend from demo.js (test mode only)
  let demoModule = null;
  const demoReady = TEST
    ? import("./demo.js").then((module) => {
        demoModule = module;
        demo = module.create();
        module.mountStrip(root, { canExit: !flagWindow });
        core.emit("demo:mode", { on: true, prompt: module.SAMPLE_PROMPT });
        return module;
      })
    : null;
  demoReady?.catch(() => {});
  const cache = new Map();
  const $ = (id) => {
    let node = cache.get(id);
    if (!node) {
      node = root.querySelector("#" + id);
      cache.set(id, node);
    }
    return node;
  };
  const money = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
  const apiOrigin = document.querySelector('meta[name="api-origin"]')?.content || location.origin;
  const apiUrl = (path) => new URL(path, apiOrigin).href;
  const slides = [...root.querySelectorAll(".flow__step")].sort((a, b) => Number(a.dataset.flowStep) - Number(b.dataset.flowStep));
  const steps = [...root.querySelectorAll("[data-step]")];
  const stepsEl = root.querySelector(".flow__steps");
  const track = root.querySelector(".flow__track");
  const viewport = root.querySelector(".flow__viewport");
  const STORE_KEY = "momentum.session_id";
  const TIER_TO_OPTION = { starter: "lean", pro: "balanced", business: "max_accuracy" };

  let currentStep = 0;
  let session = null;
  let currentRun = null;
  let stream = null;
  let pollTimer = null;
  let pendingTimer = null;
  let isOpen = false; // panel open (stage:open / stage:close)
  let busy = false; // an action() is running: the slides are inert
  let autoDelivered = false; // slid to the deliver step once for this run
  let inflightBrief = false;
  let lastSig = null; // signature of the last submitted brief
  let lastBrief = null; // {requestsPerDay, fileName} of the last submitted brief
  let preferred = null; // option_id preselected from pricing
  let hostingPref = null; // true/false after pricing Choose, null = never used
  let hostingDefault = false; // hosting toggle default: the hosting choice made in the pricing section, else off
  let pendingFocus = false;
  let checkoutOpen = false;
  let lastPct = 0;
  let lastRevision = -1; // highest progress revision applied for the current run
  let deployPoll = null; // deployment id being polled
  let pendingDeploy = null; // a restored deployment to resume polling once the current action ends

  const el = (tag, cls, text) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  };

  // ---------------------------------------------------------------- storage
  const storedId = () => {
    if (TEST) return null;
    try {
      return localStorage.getItem(STORE_KEY);
    } catch {
      return null;
    }
  };
  const storeId = (id) => {
    if (TEST) return; // the test session is never persisted
    try {
      if (id) localStorage.setItem(STORE_KEY, id);
      else localStorage.removeItem(STORE_KEY);
    } catch {
      /* private mode */
    }
  };

  const STAGE_HINTS = {
    edit: [[0, "Saving your examples…"]],
    brief: [
      [0, "Analyzing your task & traffic profile with Kimi K3.1 Pro…"],
      [4, "Designing strict Input → Output schema & 3 sample pairs…"],
      [10, "Running quality checks on examples…"],
    ],
    approve: [
      [0, "Matching base models to your budget…"],
      [5, "Calculating fixed-price quotes…"],
      [11, "Finalizing 3 fixed-price quotes…"],
    ],
    chat: [
      [0, "Updating examples & plan with Kimi K3.1 Pro…"],
      [6, "Regenerating refined Input → Output pairs…"],
    ],
    checkout: [[0, "Creating your CREEM checkout…"]],
    verify: [[0, "Checking payment status with CREEM…"]],
    restore: [[0, "Restoring your session…"]],
    train: [[0, "Starting strict real-data curation & acquiring Verda GPU…"]],
    deploy: [[0, "Provisioning Verda Serverless vLLM container & API key…"]],
    demo: [[0, "Preparing sample data…"]],
  };

  // ---------------------------------------------------------------- app:state
  let lastEmitAt = 0;
  let emitTimer = 0;
  let lastEmitted = null;

  function phase() {
    if (inflightBrief) return "brief";
    if (!session) return "none";
    if (currentRun?.status === "failed") return "failed";
    if (currentRun?.status === "completed") return "done";
    if (session.run_id || session.checkout_status === "completed") return "training";
    if (session.checkout_status === "pending") return "checkout";
    if (session.options?.length) return "plans";
    return "examples";
  }

  function stateDetail() {
    const p = phase();
    const detail = { open: isOpen, hasSession: Boolean(session) || Boolean(storedId()), phase: p };
    if (p === "training" || p === "done") detail.pct = p === "done" ? 100 : lastPct;
    const label = $("status-label")?.textContent;
    if (label && (p === "training" || p === "done" || p === "failed")) detail.label = label;
    return detail;
  }

  function emitState(force = false) {
    const detail = stateDetail();
    const structural = JSON.stringify([detail.open, detail.hasSession, detail.phase]);
    const prevStructural = lastEmitted && JSON.stringify([lastEmitted.open, lastEmitted.hasSession, lastEmitted.phase]);
    const now = Date.now();
    if (!force && lastEmitted && structural === prevStructural) {
      if (JSON.stringify(detail) === JSON.stringify(lastEmitted)) return;
      const wait = 1000 - (now - lastEmitAt);
      if (wait > 0) {
        if (!emitTimer) {
          emitTimer = setTimeout(() => {
            emitTimer = 0;
            emitState(true);
          }, wait);
        }
        return;
      }
    }
    clearTimeout(emitTimer);
    emitTimer = 0;
    lastEmitAt = now;
    lastEmitted = detail;
    core.emit("app:state", detail);
  }

  // ---------------------------------------------------------------- navigation (slides)
  const ERROR_IDS = { consult: ["consult-error"], payment: ["plan-error", "payment-error"], train: ["train-error", "deliver-error"] };

  function reachedStep() {
    if (inflightBrief || !session) return 0;
    if (currentRun?.status === "completed") return 5;
    if (session.run_id || session.checkout_status === "completed") return 4;
    if (session.checkout_id && session.checkout_status !== "expired") return 3;
    if (session.options?.length) return 2;
    return 1;
  }

  function updateNavigation() {
    const reached = reachedStep();
    steps.forEach((button, index) => {
      button.disabled = TEST ? false : index > reached;
      if (index === currentStep) button.setAttribute("aria-current", "step");
      else button.removeAttribute("aria-current");
    });
    stepsEl.style.setProperty("--i", String(currentStep));
    const started = Boolean(session?.run_id || currentRun);
    for (const back of slides[4].querySelectorAll('[data-back="3"]')) back.hidden = started;
  }

  function applySlides() {
    track.style.transform = `translateX(${-currentStep * 100}%)`;
    slides.forEach((slide, index) => {
      const active = index === currentStep;
      slide.inert = !active;
      if (active) slide.removeAttribute("aria-hidden");
      else slide.setAttribute("aria-hidden", "true");
    });
  }

  function slideTo(step) {
    if (step < 0 || step >= slides.length) return;
    if (step === currentStep) return updateNavigation();
    currentStep = step;
    applySlides();
    slides[step].scrollTop = 0;
    updateNavigation();
    focusHeading();
    emitState();
    core.emit("flow:step", { step, id: slides[step].id });
  }

  // step buttons only reach steps that are done; back buttons always go to an earlier step
  function goTo(step) {
    if (step === currentStep) return;
    if (TEST) return jumpTest(step);
    if (steps[step]?.disabled) return;
    slideTo(step);
  }

  function focusHeading() {
    if (!isOpen) return;
    if (busy) {
      pendingFocus = true;
      return;
    }
    slides[currentStep].querySelector("[tabindex='-1']")?.focus({ preventScroll: true });
  }

  function showError(area, message = "") {
    for (const id of ERROR_IDS[area] || []) {
      const error = $(id);
      if (!error) continue;
      error.textContent = message;
      error.hidden = !message;
    }
  }

  // ---------------------------------------------------------------- chat / examples
  function richText(target, text) {
    // minimal **bold** support, no HTML injection
    target.replaceChildren();
    String(text)
      .split(/(\*\*[^*]+\*\*)/g)
      .forEach((part) => {
        if (/^\*\*[^*]+\*\*$/.test(part)) target.append(el("b", "", part.slice(2, -2)));
        else if (part) target.append(document.createTextNode(part));
      });
  }

  function addMessage(text, fromUser = false) {
    const row = el("div", "app__msg" + (fromUser ? " is-user" : ""));
    const bubble = el("p", fromUser ? "bubble" : "app__reply");
    richText(bubble, text);
    row.append(bubble);
    $("chat").append(row);
    $("chat").scrollTop = $("chat").scrollHeight;
  }

  function toggleEdits(open) {
    $("chat-form").hidden = !open;
    $("revise").setAttribute("aria-expanded", String(open));
    $("revise").textContent = open ? "Cancel" : "Ask for changes";
    if (open && isOpen && !busy) $("answer").focus({ preventScroll: true });
  }

  // Examples: each card can be edited in place; Save stores the pairs as written (POST …/sample-io).
  let editingExample = null; // index of the card being edited, or null
  const prettyOutput = (value) => {
    try {
      return { text: JSON.stringify(JSON.parse(value), null, 2), json: true };
    } catch {
      return { text: value, json: false };
    }
  };

  function showExamples() {
    const pairs = session.sample_io_pairs || [];
    const locked = Boolean(session.run_id); // training started: the examples are final
    if (editingExample !== null && (locked || editingExample >= pairs.length)) editingExample = null;
    $("examples").replaceChildren(
      ...pairs.map(({ input_text: input, output_text: output }, index) => {
        const editing = editingExample === index;
        const row = el("article", "card app__ex" + (editing ? " is-editing" : ""));
        row.setAttribute("aria-label", `Example ${index + 1}`);
        const bar = el("div", "app__exbar");
        bar.append(el("span", "app__exnum", `Example ${index + 1}`));
        if (!locked && !editing) {
          const edit = el("button", "btn btn-text btn-sm app__exedit", "Edit");
          edit.type = "button";
          edit.setAttribute("aria-label", `Edit example ${index + 1}`);
          edit.disabled = editingExample !== null;
          edit.addEventListener("click", () => {
            editingExample = index;
            showExamples();
            $("examples").querySelector(".is-editing textarea")?.focus({ preventScroll: true });
          });
          bar.append(edit);
        }
        row.append(bar);
        for (const [label, value] of [
          ["Input", input],
          ["Output", output],
        ]) {
          const col = el("div", "app__col");
          const shown = label === "Output" ? prettyOutput(value) : { text: value, json: false };
          if (editing) {
            const id = `ex-${index}-${label.toLowerCase()}`;
            const lbl = el("label", "app__lbl", label);
            lbl.htmlFor = id;
            const area = el("textarea", "input app__exarea" + (shown.json ? " mono" : ""));
            area.id = id;
            area.rows = 6;
            area.maxLength = 8000;
            area.value = shown.text;
            area.dataset.field = label === "Input" ? "input_text" : "output_text";
            col.append(lbl, area);
          } else {
            col.append(el("h3", "app__lbl", label));
            const text = el("p", "app__txt" + (shown.json ? " mono" : ""), shown.text);
            text.tabIndex = 0;
            text.setAttribute("aria-label", `${label} of example ${index + 1}`);
            col.append(text);
          }
          row.append(col);
        }
        if (editing) {
          const foot = el("div", "app__exfoot");
          const cancel = el("button", "btn btn-text btn-sm", "Cancel");
          cancel.type = "button";
          cancel.addEventListener("click", () => {
            editingExample = null;
            showError("consult");
            showExamples();
          });
          const save = el("button", "btn btn-primary btn-sm", "Save");
          save.type = "button";
          save.dataset.loading = "Saving…";
          save.addEventListener("click", () => saveExample(index, row, save));
          foot.append(cancel, save);
          row.append(foot);
        }
        return row;
      }),
    );
  }

  function saveExample(index, row, button) {
    const value = (field) => row.querySelector(`textarea[data-field="${field}"]`).value.trim();
    const edited = { input_text: value("input_text"), output_text: value("output_text") };
    if (!edited.input_text || !edited.output_text) {
      showError("consult", "Input and output can't be empty.");
      return;
    }
    const pairs = (session.sample_io_pairs || []).map((p, i) =>
      i === index ? edited : { input_text: p.input_text, output_text: p.output_text },
    );
    action(
      "consult",
      async () => {
        session = await request(sessionPath() + "/sample-io", { pairs });
        editingExample = null;
        renderSession();
      },
      button,
      "edit",
    );
  }

  // ---------------------------------------------------------------- pending banner + request + action
  function startPendingBanner(hintKey, fallbackText) {
    clearInterval(pendingTimer);
    const hints = STAGE_HINTS[hintKey] || [[0, fallbackText || "Working…"]];
    const started = Date.now();
    const tick = () => {
      const sec = Math.floor((Date.now() - started) / 1000);
      let label = hints[0][1];
      for (const [atSec, text] of hints) if (sec >= atSec) label = text;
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

  // seam 1 of 2: every API call. In test mode the fake backend from demo.js answers.
  async function request(path, requestBody, options = {}) {
    if (TEST) {
      await demoReady;
      return demo.request(path, requestBody);
    }
    let response;
    try {
      response = await fetch(
        apiUrl("/api/v1/" + path),
        requestBody === undefined
          ? options
          : {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify(requestBody),
            },
      );
    } catch (error) {
      if (error instanceof TypeError) throw new Error("Can't reach the server. Check your connection and try again.");
      throw error;
    }
    const text = await response.text();
    let result = {};
    try {
      result = text ? JSON.parse(text) : {};
    } catch {
      result = { detail: text };
    }
    if (!response.ok) {
      const detail = Array.isArray(result.detail) ? result.detail.map((item) => item.msg).join(". ") : result.detail;
      const error = new Error(detail || response.statusText);
      error.status = response.status;
      throw error;
    }
    return result;
  }

  // seam 2 of 2: the live run stream (an EventSource, or an object with the same addEventListener/close in test mode).
  function openStream(runId) {
    if (TEST) return demo.openStream(runId);
    return new EventSource(apiUrl("/api/v1/runs/" + encodeURIComponent(runId) + "/stream"));
  }

  // external links (CREEM checkout, Verda console) are inert in test mode
  function setLink(node, url) {
    if (TEST) {
      node.href = "#";
      node.setAttribute("aria-disabled", "true");
      node.tabIndex = -1;
      return;
    }
    node.href = url || "";
  }

  const sessionPath = () => "sessions/" + encodeURIComponent(session.session_id);

  // Returns the error message (string) when `work` failed, otherwise null.
  async function action(area, work, button, hintKey) {
    if (busy) return null;
    const originalLabel = button ? [...button.childNodes] : null;
    const loadingLabel = button?.dataset?.loading || "Working…";
    const prevFocus = document.activeElement;
    if (button) {
      button.disabled = true;
      button.textContent = loadingLabel;
      $("action-status").textContent = loadingLabel;
    }
    startPendingBanner(hintKey, loadingLabel);
    busy = true;
    viewport.inert = true;
    root.setAttribute("aria-busy", "true");
    root.classList.add("is-busy");
    showError(area);
    let failure = null;
    try {
      await work();
    } catch (error) {
      failure = error.message || String(error);
      showError(area, failure);
    } finally {
      stopPendingBanner();
      if (button && originalLabel) {
        button.replaceChildren(...originalLabel);
        button.disabled = false;
        $("action-status").textContent = "";
      }
      busy = false;
      if (pendingDeploy) {
        const dep = pendingDeploy;
        pendingDeploy = null;
        setTimeout(() => resumeDeployment(dep));
      }
      viewport.inert = false;
      root.removeAttribute("aria-busy");
      root.classList.remove("is-busy");
      if (isOpen) {
        if (pendingFocus) {
          pendingFocus = false;
          focusHeading();
        } else if (prevFocus && prevFocus !== document.body && root.contains(prevFocus) && prevFocus.getClientRects().length && !prevFocus.disabled && !prevFocus.closest("[inert]")) {
          prevFocus.focus({ preventScroll: true });
        }
      }
    }
    return failure;
  }

  // ---------------------------------------------------------------- checkout rendering
  function selectedOption() {
    if (!session?.options?.length) return null;
    return (
      session.options.find((o) => o.option_id === session.selected_option_id) ||
      session.options.find((o) => o.recommended) ||
      session.options[0]
    );
  }

  // true: go to the payment slide; false: back to the plan slide (only while the user is on one of the two)
  function showCheckout(open) {
    checkoutOpen = open;
    if (currentStep === 2 || currentStep === 3) slideTo(open ? 3 : 2);
  }

  // Names are the site's; prices come from the backend (backend/app/clients/hosting_catalog.py: $50 / $100 / $200).
  const TIERS = [
    { id: "lean", name: "Starter", size: "Small model", list: 50 },
    { id: "balanced", name: "Pro", size: "Medium model", list: 100 },
    { id: "max_accuracy", name: "Business", size: "Large model", list: 200 },
  ];
  const tierOf = (optionId) => TIERS.find((t) => t.id === optionId) || null;
  const listMoney = (n) => (Number.isInteger(n) ? `$${n}` : money.format(n));
  const sizeOf = (option, tier) => (option?.model_params_b ? `${option.model_params_b}B model` : tier?.size || "");
  const priceOf = (option, tier) => option?.pricing?.fixed_customer_price_usd ?? tier?.list;
  const rateText = (rate) => `$${Number(rate).toFixed(3)} per request`;
  const hostingChosen = () => $("include-monthly").checked;
  const dailyRequests = () => Number(session?.request?.usage?.requests_per_day || lastBrief?.requestsPerDay || 1000);
  const hostedEstimate = (option) => Math.max(1, (option?.request_price_usd || 0) * dailyRequests() * 30);

  function showTiers(options) {
    const shown = TIERS.filter((t) => options.some((o) => o.option_id === t.id));
    const has = (id) => options.some((o) => o.option_id === id);
    const pickId =
      (has(session.selected_option_id) && tierOf(session.selected_option_id) ? session.selected_option_id : null) ||
      (has(preferred) ? preferred : null) ||
      options.find((o) => o.recommended && tierOf(o.option_id))?.option_id ||
      (has("balanced") ? "balanced" : null) ||
      shown[0]?.id;
    $("tiers").replaceChildren(
      ...shown.map((tier) => {
        const option = options.find((o) => o.option_id === tier.id);
        const label = el("label", "app__plan");
        const radio = el("input");
        radio.type = "radio";
        radio.name = "tier";
        radio.value = tier.id;
        radio.className = "app__radio";
        radio.checked = tier.id === pickId;
        label.classList.toggle("is-on", radio.checked);

        const name = el("h4", "app__pname", tier.name);
        if (option.recommended) name.append(el("span", "tag tag-or app__prec", "Recommended"));
        const amount = priceOf(option, tier);
        const price = el("p", "app__pbig tnum");
        price.append(el("sup", "", "$"), document.createTextNode(Number.isInteger(amount) ? String(amount) : amount.toFixed(2)));
        const list = el("ul", "app__pul");
        list.append(el("li", "", `${option.model_id} on Verda ${option.training_gpu}`), el("li", "", "Weights to download"));
        if (option.request_price_usd) list.append(el("li", "app__prate", `Hosted API: ${rateText(option.request_price_usd)}`));
        const body = el("div", "app__pbody");
        body.append(name, el("p", "app__psz", sizeOf(option, tier)), price, el("p", "app__pper", "per model, fixed upfront"), list);
        label.append(radio, body);
        radio.addEventListener("change", () => {
          for (const l of $("tiers").querySelectorAll(".app__plan")) l.classList.toggle("is-on", l.querySelector("input").checked);
          syncHost();
        });
        return label;
      }),
    );
    // hosting toggle: the choice made in pricing, else off; once a checkout exists it shows the checkout's delivery mode
    if (session.checkout_id && session.delivery_mode) $("include-monthly").checked = session.delivery_mode === "hosted";
    else if (!session.checkout_id) $("include-monthly").checked = hostingPref ?? hostingDefault;
    syncHost();
  }

  const pickedOption = () => {
    const id = $("tiers").querySelector("input:checked")?.value;
    return session?.options?.find((o) => o.option_id === id) || selectedOption();
  };

  // Hosting is billed per successful request (backend TIERS), with a $1 monthly minimum and a 30-day trial.
  function syncHost() {
    const on = hostingChosen();
    $("plan-host").classList.toggle("is-on", on);
    const option = pickedOption();
    const rate = option?.request_price_usd;
    $("plan-host-price").textContent = rate ? `${rateText(rate)} · $1 monthly minimum` : "Billed by usage";
    $("plan-host-note").textContent = on && rate
      ? `$0 today. Your first invoice comes after 30 days and includes ${listMoney(priceOf(option, tierOf(option.option_id)))} for training plus hosting. About ${money.format(hostedEstimate(option))}/month at ${dailyRequests().toLocaleString("en-US")} requests a day.`
      : "Serverless endpoint with your API key; scales to zero when idle. Billed through CREEM.";
  }

  // Pay summary: plan, hosting line and the amount the checkout charges (the plan price; a differing
  // backend amount is shown as charged, with the plan price struck through).
  function renderPay(option) {
    const tier = tierOf(option?.option_id);
    const hosted = (session?.delivery_mode || (hostingChosen() ? "hosted" : "download")) === "hosted";
    $("pay-plan").textContent = tier ? `${tier.name} · ${sizeOf(option, tier)}` : option?.label || "";
    $("pay-hosting").hidden = !hosted;
    if (hosted && option?.request_price_usd) {
      $("pay-hosting").textContent = `Hosting on Verda: ${rateText(option.request_price_usd)}, $1 monthly minimum`;
    }
    const due = priceOf(option, tier);
    $("price-was").hidden = true;
    if (hosted) {
      $("price").textContent = "$0 today";
      $("pay-for").textContent = due == null ? "" : `First invoice after 30 days: ${listMoney(due)} for training, plus hosting`;
    } else {
      $("price").textContent = due == null ? "" : listMoney(due);
      $("pay-for").textContent = "one-time payment";
    }
  }

  function renderDeployment(dep) {
    if (!dep) {
      $("deployment-card").hidden = true;
      return;
    }
    $("deployment-card").hidden = false;
    const live = dep.status === "healthy";
    $("deploy-status-pill").textContent = live ? "Live" : dep.status === "error" ? "Failed" : dep.status === "stopped" ? "Stopped" : "Deploying…";
    $("deploy-status-pill").classList.toggle("tag-teal", live);
    $("deploy-api-url").textContent = dep.chat_completions_url;
    $("deploy-api-key").textContent = dep.api_key;
    $("deploy-console-row").hidden = !dep.verda_console_url;
    if (dep.verda_console_url) setLink($("deploy-console-link"), dep.verda_console_url);
    // one deployment per run: the action goes away once it exists, and comes back only after a failure
    $("deploy-verda").hidden = dep.status !== "error" && dep.status !== "stopped";
    if (dep.error) showError("train", dep.error);
    $("deploy-curl").textContent =
      `curl -X POST "${dep.chat_completions_url}" \\\n` +
      `  -H "Authorization: Bearer ${dep.api_key}" \\\n` +
      `  -H "Content-Type: application/json" \\\n` +
      `  -d '{"model":"${dep.model_name}","messages":[{"role":"user","content":"Test sample request"}]}'`;
  }

  function renderSession() {
    showExamples();
    $("chat").replaceChildren();
    // the first user message is the brief itself
    (session.messages || []).forEach((turn, i) => {
      if (i === 0 && turn.role === "user") return;
      addMessage(turn.content, turn.role === "user");
    });
    $("chat").hidden = !$("chat").children.length;
    $("revise").hidden = Boolean(session.checkout_id && session.checkout_status === "completed");
    toggleEdits(false);

    if (session.options?.length) showTiers(session.options);
    if (session.checkout_id) {
      renderPay(selectedOption());
      setLink($("creem-link"), session.checkout_url);
      $("creem-link").hidden = session.checkout_status !== "pending" || !session.checkout_url;
      $("sandbox-pay").hidden = session.checkout_status !== "pending" || session.creem_mode !== "test_sandbox";
      const paid = session.checkout_status === "completed";
      $("pay-done").hidden = !paid;
      $("pay").hidden = paid;
      if (!TEST) $("sandbox").checked = session.creem_mode === "test_sandbox";
    }
    renderHosting();
    updateNavigation();
    emitState();
  }

  // ---------------------------------------------------------------- run view: progress, logs
  // One bar per run: progress never moves backward and only a completed run shows 100%.
  function applyProgress(p, { completed = false } = {}) {
    if (!p) return;
    if (p.revision != null && p.revision < lastRevision) return; // stale or reordered update
    if (p.revision != null) lastRevision = p.revision;
    const pct = completed ? 100 : Math.min(99, Math.max(lastPct, p.progress_pct || 0));
    showProgress(pct, p.status_text || "Training", p.eta_seconds);
    appendLog(p.status_text);
  }

  function showProgress(percent, label, etaSeconds) {
    const clamped = Math.max(0, Math.min(100, Math.round(percent || 0)));
    lastPct = clamped;
    $("progress").value = clamped;
    const eta = etaSeconds > 0 ? Math.ceil(etaSeconds / 60) : 0;
    $("percent").textContent = `${clamped}%`;
    $("percent").title = eta ? `${clamped}% · ~${eta} min left` : "";
    if (label && $("status-label").textContent !== label) $("status-label").textContent = label;
    emitState();
  }

  function appendLog(label) {
    if (!label) return;
    const logs = $("logs");
    if (logs.lastElementChild?.textContent !== label) {
      logs.append(el("li", "", label));
      logs.scrollTop = logs.scrollHeight;
    }
  }

  // ---------------------------------------------------------------- provenance
  let provKey = "";
  function renderProvenance(ds) {
    if (!ds?.provenance) return;
    const p = ds.provenance;
    const key = JSON.stringify([ds.total_samples, ds.train_count, ds.val_count, p.user_real_pct, p.external_real_pct, p.synthetic_pct]);
    if (key === provKey) return;
    provKey = key;
    const box = $("provenance");
    box.hidden = false;
    box.replaceChildren();
    const title = el("div", "card-title");
    title.append(el("span", "", "Where your training data came from"));
    if (p.skipped_keenable) title.append(el("span", "tag tag-teal", "Own data was enough"));
    const segs = [
      ["Your data", p.user_real_pct, p.user_seed_count, "app__seg-user"],
      ["Keenable & Hugging Face", p.external_real_pct, (p.keenable_real_count || 0) + (p.hf_real_count || 0), "app__seg-ext"],
      ["Synthetic", p.synthetic_pct, p.synthetic_count, "app__seg-syn"],
    ];
    const bar = el("div", "app__bar");
    bar.setAttribute("role", "img");
    bar.setAttribute("aria-label", segs.map(([n, pct]) => `${n} ${Math.round(pct)}%`).join(", "));
    segs
      .filter(([, pct]) => pct > 0)
      .forEach(([, pct, , cls], i) => {
        const seg = el("i", "app__seg " + cls);
        seg.style.flexGrow = String(pct);
        seg.style.animationDelay = `${i * 160}ms`;
        bar.append(seg);
      });
    const legend = el("ul", "app__plegend");
    for (const [name, pct, count, cls] of segs) {
      const li = el("li");
      li.append(el("i", "app__sw " + cls), el("span", "", `${name}: `), el("b", "tnum", `${count}`), el("span", "app__pp tnum", ` (${Math.round(pct)}%)`));
      legend.append(li);
    }
    box.append(title, bar, legend, el("p", "app__pline tnum", `${ds.total_samples} examples · ${ds.train_count} train / ${ds.val_count} validation`));
    if (p.skipped_keenable) box.append(el("p", "note", "Skipped Keenable: your data was enough."));
    if (p.policy_note) box.append(el("p", "note", p.policy_note));
  }

  // ---------------------------------------------------------------- telemetry tiles + decision
  let tilesBuilt = false;
  const tileVals = {};
  function updateTiles({ step, total, eta }) {
    const box = $("telemetry-tiles");
    if (!tilesBuilt) {
      tilesBuilt = true;
      box.replaceChildren();
      for (const [key, label] of [
        ["step", "Step"],
        ["eta", "Time left"],
      ]) {
        const tile = el("div", "tile");
        const b = el("b", "", "—");
        tile.append(b, el("span", "", label));
        tileVals[key] = b;
        box.append(tile);
      }
    }
    box.hidden = false;
    tileVals.step.textContent = step == null ? "—" : total ? `${step}/${total}` : String(step);
    tileVals.eta.textContent = eta > 0 ? `~${Math.ceil(eta / 60)} min` : "—";
  }

  let decisionSticky = false;
  function renderDecision(actionName, reasoning) {
    const box = $("decision-line");
    const stop = actionName && actionName !== "continue";
    if (!stop && decisionSticky) return;
    if (stop) decisionSticky = true;
    const lines = {
      continue: "Supervisor: keep training.",
      stop_early_success: "Supervisor: target reached, stopped early.",
      stop_early_retrain: "Supervisor: stopped, retraining with adjusted settings.",
      stop_budget_cap: "Supervisor: near the budget cap, kept the best checkpoint.",
    };
    box.replaceChildren();
    box.classList.toggle("is-stop", Boolean(stop));
    if (stop) {
      box.append(el("b", "", lines[actionName] || `Supervisor: ${actionName}.`));
      if (reasoning) box.append(el("span", "", reasoning));
    } else {
      box.append(el("span", "", `${lines.continue}${reasoning ? " " + reasoning : ""}`));
    }
    box.hidden = false;
  }

  // ---------------------------------------------------------------- loss chart
  const chart = { attempt: null, total: 0, pts: new Map(), stop: null, last: 0, timer: 0 };

  function resetChart(attemptNo) {
    chart.attempt = attemptNo;
    chart.total = 0;
    chart.pts = new Map();
    chart.stop = null;
    decisionSticky = false;
    const chip = $("app-attempt-chip");
    chip.hidden = attemptNo == null;
    chip.textContent = attemptNo == null ? "" : `Attempt ${attemptNo}`;
    scheduleChart(true);
  }

  function chartPoint(p) {
    const old = chart.pts.get(p.step) || { step: p.step };
    chart.pts.set(p.step, {
      step: p.step,
      train: p.train_loss ?? old.train,
      val: p.eval_loss ?? old.val,
      acc: p.eval_accuracy ?? old.acc,
    });
  }

  function scheduleChart(immediate = false) {
    if (chart.timer) return;
    const wait = immediate ? 0 : Math.max(0, 1000 - (Date.now() - chart.last));
    chart.timer = setTimeout(() => {
      chart.timer = 0;
      requestAnimationFrame(drawChart);
    }, wait);
  }

  function drawChart() {
    chart.last = Date.now();
    const host = $("loss-chart");
    const pts = [...chart.pts.values()].filter((p) => !(p.step === 0 && !p.train)).sort((a, b) => a.step - b.step);
    if (!pts.length) {
      host.replaceChildren(el("p", "app__empty", "Waiting for the first training step."));
      return;
    }
    const narrow = (host.clientWidth || 600) < 460;
    const W = narrow ? 380 : 600;
    const H = narrow ? 180 : 200;
    const L = 38;
    const R = W - 38;
    const T = 14;
    const B = H - 26;
    const maxStep = pts[pts.length - 1].step;
    const total = Math.max(chart.total || 0, maxStep, 1);
    const xs = (s) => L + (Math.min(s, total) / total) * (R - L);
    const lossMax = Math.max(0.1, ...pts.map((p) => Math.max(p.train || 0, p.val || 0))) * 1.1;
    const yl = (v) => B - (Math.max(0, v) / lossMax) * (B - T);
    const ya = (v) => B - Math.max(0, Math.min(1, v)) * (B - T);
    const line = (key, y) =>
      pts
        .filter((p) => p[key] != null)
        .map((p) => `${xs(p.step).toFixed(1)},${y(p[key]).toFixed(1)}`);
    const trainPts = line("train", yl);
    const valPts = line("val", yl);
    const accPts = line("acc", ya);
    const grid = [0.25, 0.5, 0.75].map((f) => `<line class="app__grid" x1="${L}" x2="${R}" y1="${(B - f * (B - T)).toFixed(1)}" y2="${(B - f * (B - T)).toFixed(1)}"/>`).join("");
    const lossTicks = [0, 0.5, 1].map((f) => `<text class="app__tick" x="${L - 6}" y="${(B - f * (B - T) + 4).toFixed(1)}" text-anchor="end">${(f * lossMax).toFixed(f ? 2 : 0)}</text>`).join("");
    const accTicks = [0, 0.5, 1].map((f) => `<text class="app__tick app__tick-acc" x="${R + 6}" y="${(B - f * (B - T) + 4).toFixed(1)}">${Math.round(f * 100)}%</text>`).join("");
    const poly = (cls, list) => (list.length ? `<polyline class="${cls}" points="${list.join(" ")}"/>` : "");
    const dot = (cls, list) => {
      if (!list.length) return "";
      const [x, y] = list[list.length - 1].split(",");
      return `<circle class="${cls}" cx="${x}" cy="${y}" r="3.2"/>`;
    };
    let stopMark = "";
    if (chart.stop != null) {
      const x = xs(chart.stop).toFixed(1);
      const anchor = Number(x) > R - 56 ? "end" : "start";
      const tx = anchor === "end" ? Number(x) - 5 : Number(x) + 5;
      stopMark = `<line class="app__stop" x1="${x}" x2="${x}" y1="${T}" y2="${B}"/><text class="app__stoplbl" x="${tx}" y="${T + 10}" text-anchor="${anchor}">early stop</text>`;
    }
    host.innerHTML =
      `<svg viewBox="0 0 ${W} ${H}" width="100%" role="presentation" focusable="false">` +
      `${grid}<line class="app__base" x1="${L}" x2="${R}" y1="${B}" y2="${B}"/>${lossTicks}${accTicks}` +
      `<text class="app__tick" x="${L}" y="${H - 6}">0</text><text class="app__tick" x="${R}" y="${H - 6}" text-anchor="end">step ${total}</text>` +
      `${stopMark}${poly("app__ln app__ln-train", trainPts)}${poly("app__ln app__ln-val", valPts)}${poly("app__ln app__ln-acc", accPts)}` +
      `${dot("app__dot app__dot-train", trainPts)}${dot("app__dot app__dot-val", valPts)}${dot("app__dot app__dot-acc", accPts)}</svg>`;
  }

  // ---------------------------------------------------------------- run state
  const loggedAttempts = new Set();
  let lastTelemetryAt = 0;

  function logAttempt(a) {
    const key = `${a.attempt_number}`;
    if (loggedAttempts.has(key)) return;
    loggedAttempts.add(key);
    appendLog(`Attempt ${a.attempt_number} · ${a.phase} · ${a.model_id} on ${a.gpu_code}${a.is_spot ? " (spot)" : ""}`);
  }

  function applyAttempts(run) {
    const attempts = run.attempts || [];
    const last = attempts[attempts.length - 1];
    if (!last) return;
    attempts.forEach(logAttempt);
    if (chart.attempt !== last.attempt_number) resetChart(last.attempt_number);
    for (const point of last.loss_curve || []) chartPoint(point);
    if (last.loss_curve?.length) scheduleChart();
    if (Date.now() - lastTelemetryAt > 5000 && last.loss_curve?.length) {
      const lp = last.loss_curve[last.loss_curve.length - 1];
      updateTiles({
        step: lp.step,
        total: chart.total || null,
        eta: run.progress?.eta_seconds,
      });
    }
  }

  function applyDecisions(run) {
    const list = run.kimi_decisions || [];
    const last = list[list.length - 1];
    if (!last) return;
    renderDecision(last.action, last.reasoning);
    if (last.action !== "continue" && chart.stop == null) {
      const m = /step[_-]?(\d+)/i.exec(last.stage || "");
      if (m) {
        chart.stop = Number(m[1]);
        scheduleChart();
      }
    }
  }

  function applyRunState(run) {
    if (!run) return;
    currentRun = run;
    $("app-live").hidden = false;
    if (run.reused_warm_gpu) {
      $("warm-gpu-badge").hidden = false;
      $("warm-gpu-badge").textContent = "Warm GPU reused (skipped CUDA/PyTorch download)";
    }
    if (run.progress && run.status !== "completed") applyProgress(run.progress);
    if (run.dataset) renderProvenance(run.dataset);
    applyAttempts(run);
    applyDecisions(run);
    if (run.status === "failed") {
      stopWatchingRun();
      const reason =
        run.error_message || run.attempts?.[run.attempts.length - 1]?.stop_reason || run.progress?.status_text || "Training failed.";
      showError("train", reason);
      // The backend retries a failed run only before GPU work started (or after a storage preflight failure).
      const retryable = !(run.attempts?.length || run.total_accrued_verda_usd) || /Shared storage (is unavailable|preflight failed)/.test(run.error_message || "");
      $("train").hidden = !retryable;
      $("train").textContent = "Try again";
      $("train").disabled = false;
    } else if (run.status === "completed") {
      stopWatchingRun();
      showError("train");
      showProgress(100, run.progress?.status_text || "Training complete", 0);
      $("train").hidden = true;
      $("delivery-panel").hidden = false;
      renderHosting();
      if (run.artifact_ready) {
        $("download-model").hidden = false;
        if (!TEST) $("download-model").href = apiUrl(`/api/v1/runs/${encodeURIComponent(run.run_id)}/download`);
      } else {
        $("download-model").hidden = true;
      }
      if (run.deployment) {
        renderDeployment(run.deployment);
        if (run.deployment.status === "deploying") resumeDeployment(run.deployment);
      }
      updateNavigation();
      if (!autoDelivered) {
        autoDelivered = true;
        slideTo(5);
      }
    }
    emitState(run.status === "completed" || run.status === "failed");
  }

  function stopWatchingRun() {
    stream?.close();
    stream = null;
    clearInterval(pollTimer);
    pollTimer = null;
  }

  function watchRun(runId) {
    stopWatchingRun();
    const path = "/api/v1/runs/" + encodeURIComponent(runId);
    $("train").hidden = true; // running: no second start (a failed run shows "Try again")
    $("app-live").hidden = false;
    scheduleChart(true);
    showError("train");

    const job = openStream(runId);
    stream = job;

    const onRunSnapshot = (event) => applyRunState(JSON.parse(event.data));
    for (const name of ["run_snapshot", "run_complete", "run_failed"]) job.addEventListener(name, onRunSnapshot);
    job.addEventListener("progress", (event) => applyProgress(JSON.parse(event.data)));
    job.addEventListener("dataset_ready", (event) => renderProvenance(JSON.parse(event.data)));
    job.addEventListener("attempt_started", (event) => {
      const a = JSON.parse(event.data);
      logAttempt(a);
      if (chart.attempt !== a.attempt_number) resetChart(a.attempt_number);
    });
    job.addEventListener("telemetry", (event) => {
      const data = JSON.parse(event.data);
      const t = data.telemetry;
      lastTelemetryAt = Date.now();
      if (data.progress) applyProgress(data.progress);
      if (t) {
        chart.total = t.total_steps || chart.total;
        chartPoint(t);
        updateTiles({
          step: t.step,
          total: t.total_steps,
          eta: data.progress?.eta_seconds ?? t.eta_seconds,
        });
        if (data.directive) {
          renderDecision(data.directive.action, data.directive.reasoning);
          if (data.directive.action !== "continue" && chart.stop == null) chart.stop = t.step;
        }
        scheduleChart();
      }
    });
    job.addEventListener("artifacts_ready", (event) => {
      const data = JSON.parse(event.data);
      $("download-model").hidden = false;
      if (!TEST) $("download-model").href = apiUrl(data.download_url || path + "/download");
    });
    job.addEventListener("error", (event) => {
      if (stream !== job) return;
      // the server sends `error` with {code, message} (e.g. not_found); the browser sends a bare one on disconnect
      if (event.data) {
        try {
          const detail = JSON.parse(event.data);
          if (detail.code === "not_found") return showError("train", detail.message);
        } catch {
          /* not JSON */
        }
      }
      if (job.readyState === EventSource.CLOSED) return;
      showError("train", "Live updates paused. Retrying…");
    });
    job.addEventListener("heartbeat", () => {});
    job.addEventListener("open", () => {
      if ($("train-error").textContent.startsWith("Live updates paused")) showError("train");
    });

    // Resilient HTTP poll fallback every 3s so proxy SSE buffering/reconnects NEVER freeze the bar
    pollTimer = setInterval(async () => {
      try {
        const latest = await request("runs/" + encodeURIComponent(runId));
        applyRunState(latest);
      } catch {
        /* ignore transient poll blips */
      }
    }, 3000);
  }

  function resetRunUi() {
    stopWatchingRun();
    currentRun = null;
    lastRevision = -1;
    lastPct = 0;
    deployPoll = null;
    autoDelivered = false;
    provKey = "";
    loggedAttempts.clear();
    lastTelemetryAt = 0;
    $("delivery-panel").hidden = true;
    $("deployment-card").hidden = true;
    $("app-live").hidden = true;
    $("provenance").hidden = true;
    $("telemetry-tiles").hidden = true;
    $("decision-line").hidden = true;
    resetChart(null);
    $("train").hidden = false;
    $("train").disabled = false;
    $("train").textContent = "Start training";
    $("logs").replaceChildren();
    showProgress(0, "Ready to train");
  }

  // ---------------------------------------------------------------- panel open / close (owned by stage.js)
  core.on("stage:open", ({ via } = {}) => {
    isOpen = true;
    if (via === "submit") slideTo(0);
    else focusHeading();
    emitState(true);
  });
  core.on("stage:close", () => {
    isOpen = false;
    emitState(true);
  });

  // ---------------------------------------------------------------- navigation + copy
  steps.forEach((button, index) => button.addEventListener("click", () => goTo(index)));
  root.querySelectorAll("[data-back]").forEach((button) => button.addEventListener("click", () => slideTo(Number(button.dataset.back))));
  root.addEventListener("click", async (event) => {
    if (TEST && event.target.closest('a[aria-disabled="true"]')) event.preventDefault();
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

  // ---------------------------------------------------------------- step 0: brief (from intake:submit)
  const sigOf = (d) =>
    JSON.stringify([d.prompt, d.budgetUsd, d.requestsPerDay ?? null, d.inferenceBudget ?? null, d.file?.name || null, d.file?.size ?? null]);

  function resetUrl(keepSession) {
    if (TEST) return; // keep ?demo=1 / #demo, never put the test session in the URL
    const url = new URL(location.href);
    if (keepSession) url.search = new URLSearchParams({ session_id: keepSession });
    else url.search = "";
    history.replaceState(null, "", url);
  }

  // POST sessions from the brief fields; renders step 1. `slide: false` while fast-forwarding in test mode.
  async function createFromBrief(d, sig, { slide = true } = {}) {
    const file = d.file || null;
    const seedText = file ? await file.text() : null;
    if (seedText && Array.from(seedText).length > 1000000) {
      throw new Error("Training data exceeds the limit of one million characters.");
    }
    const saved = session?.request;
    const seed = seedText ?? (session && lastBrief && !lastBrief.fileName ? (saved?.seed_data ?? null) : null);
    const payload = {
      prompt: d.prompt,
      budget_usd: Math.min(1000, Math.max(3, Number(d.budgetUsd) || 3)),
      usage: {
        ...(d.requestsPerDay != null && { requests_per_day: d.requestsPerDay }),
        ...(d.inferenceBudget != null && { inference_budget_usd_per_month: d.inferenceBudget }),
      },
      seed_data: seed,
      seed_data_format: "auto",
    };
    session = await request("sessions", payload);
    inflightBrief = false;
    lastSig = sig;
    lastBrief = { requestsPerDay: d.requestsPerDay, fileName: d.file?.name || null };
    storeId(session.session_id);
    resetUrl(session.session_id);
    resetRunUi();
    $("answer").value = "";
    for (const area of ["consult", "payment", "train"]) showError(area);
    checkoutOpen = false;
    renderSession();
    if (slide) slideTo(1);
  }

  async function startBrief(d) {
    if (inflightBrief || busy) return;
    hostingDefault = d.hosting ?? false;
    const sig = sigOf(d);
    if (session && sig === lastSig) {
      // unchanged brief: no new POST, go to the saved step
      slideTo(reachedStep());
      return;
    }
    inflightBrief = true;
    showError("consult");
    updateNavigation();
    core.emit("intake:busy", { busy: true });
    emitState(true);

    const failure = await action(
      "brief",
      () => createFromBrief(d, sig),
      null,
      "brief",
    );
    inflightBrief = false;
    if (failure) core.emit("intake:error", { message: failure });
    updateNavigation();
    emitState(true);
    core.emit("intake:busy", { busy: false });
  }

  // ---------------------------------------------------------------- step 1: examples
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
      $("chat-form").dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    }
  });
  $("revise").addEventListener("click", () => toggleEdits($("chat-form").hidden));
  $("approve").addEventListener("click", () =>
    action(
      "consult",
      async () => {
        if (!session.options?.length) session = await request(sessionPath() + "/confirm-io", {});
        renderSession();
        slideTo(2);
      },
      $("approve"),
      "approve",
    ),
  );
  // ---------------------------------------------------------------- step 2: plan, checkout, sandbox
  // delivery_mode "hosted": CREEM opens a metered subscription ($0 today, training on the first invoice);
  // "download": a one-time payment for the training only.
  const chosenDelivery = () => (hostingChosen() ? "hosted" : "download");
  async function createCheckout(optionId, sandbox, delivery = chosenDelivery()) {
    const next = await request(sessionPath() + "/checkout", { option_id: optionId, delivery_mode: delivery, use_test_sandbox: sandbox });
    if (next.delivery_mode !== delivery || next.selected_option_id !== optionId) {
      throw new Error("Checkout could not confirm your plan and hosting choice. Please try again.");
    }
    if (!next.checkout_url && !TEST) throw new Error("CREEM did not return a checkout link. Please try again.");
    return next;
  }

  $("include-monthly").addEventListener("change", () => syncHost());

  // the test-checkout switch re-creates the checkout in the other mode
  $("sandbox").addEventListener("change", () => {
    if (!session?.checkout_id) return;
    const wanted = $("sandbox").checked;
    action(
      "payment",
      async () => {
        try {
          session = await createCheckout(session.selected_option_id, wanted, session.delivery_mode || chosenDelivery());
        } catch (error) {
          $("sandbox").checked = !wanted;
          throw error;
        }
        renderSession();
      },
      null,
      "checkout",
    );
  });
  $("open-checkout").addEventListener("click", () =>
    action(
      "payment",
      async () => {
        if (session.checkout_status === "completed") return slideTo(4);
        const picked = $("tiers").querySelector("input:checked")?.value;
        if (!picked) throw new Error("Choose a plan to continue.");
        const sandbox = $("sandbox").checked;
        if (
          session.checkout_status !== "pending" ||
          picked !== session.selected_option_id ||
          chosenDelivery() !== session.delivery_mode ||
          sandbox !== (session.creem_mode === "test_sandbox")
        ) {
          session = await createCheckout(picked, sandbox);
        }
        renderSession();
        if (session.checkout_id && session.checkout_status !== "expired") showCheckout(true);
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
      slideTo(4);
      await startOrResume();
    } else {
      showError(
        "payment",
        session.checkout_status === "expired"
          ? "Checkout expired. Choose a plan to open a new checkout."
          : "Payment is still pending. Complete checkout in CREEM, then check again.",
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
          slideTo(4);
          await startOrResume();
        }
      },
      $("sandbox-pay"),
      "verify",
    ),
  );

  // ---------------------------------------------------------------- step 3: train, deploy
  async function startRun(retryRunId = null) {
    const query = retryRunId ? "?retry_failed_run=" + encodeURIComponent(retryRunId) : "";
    const run = await request(sessionPath() + "/start" + query, {});
    session.run_id = run.run_id;
    lastRevision = -1;
    lastPct = 0;
    currentRun = null;
    autoDelivered = false;
    updateNavigation();
    provKey = "";
    loggedAttempts.clear();
    $("logs").replaceChildren();
    $("provenance").hidden = true;
    $("telemetry-tiles").hidden = true;
    $("decision-line").hidden = true;
    resetChart(null);
    showProgress(0, "Starting strict real-data curation…");
    applyRunState(run);
    if (run.status !== "completed" && run.status !== "failed") watchRun(run.run_id);
    emitState(true);
  }

  // After a confirmed payment: start training once, or attach to the run that already exists.
  async function startOrResume() {
    if (session.run_id) {
      if (!currentRun || currentRun.run_id !== session.run_id) watchRun(session.run_id);
      return;
    }
    try {
      await startRun();
    } catch (error) {
      showError("train", error.message);
      $("train").hidden = false;
      $("train").textContent = "Start training";
    }
  }

  $("train").addEventListener("click", () =>
    action("train", () => startRun(currentRun?.status === "failed" ? currentRun.run_id : null), $("train"), "train"),
  );

  // Polls one deployment until it is live or failed (5 s, up to 7.5 min). Never creates a second one.
  async function pollDeployment(dep) {
    deployPoll = dep.deployment_id;
    renderDeployment(dep);
    for (let poll = 0; dep.status === "deploying" && poll < 90 && deployPoll === dep.deployment_id; poll++) {
      await new Promise((resolve) => setTimeout(resolve, TEST ? 400 : 5000));
      dep = await request("deployments/" + encodeURIComponent(dep.deployment_id), undefined, { cache: "no-store" });
      if (currentRun) currentRun.deployment = dep;
      renderDeployment(dep);
    }
    if (dep.error) throw new Error(dep.error);
    if (dep.status === "deploying") throw new Error("The hosted model is still starting. Refresh this page to check again.");
  }

  // Restores a deployment that was still starting (after a refresh), without creating another one.
  function resumeDeployment(dep) {
    if (deployPoll === dep.deployment_id) return;
    if (busy) {
      pendingDeploy = dep;
      return;
    }
    action("train", () => pollDeployment(dep), $("deploy-verda"), "deploy");
  }

  async function deployPaidModel(runId) {
    const existing = currentRun?.deployment;
    if (existing && existing.status !== "error" && existing.status !== "stopped") return pollDeployment(existing);
    $("deploy-verda").textContent = "Starting…";
    const dep = await request(`runs/${encodeURIComponent(runId)}/deploy`, { min_replicas: 0, max_replicas: 2, is_spot: true });
    if (currentRun) currentRun.deployment = dep;
    await pollDeployment(dep);
  }

  $("deploy-verda").addEventListener("click", () =>
    action(
      "train",
      async () => {
        const runId = currentRun?.run_id || session?.run_id;
        if (!runId) throw new Error("Train a model before deploying to Verda.");
        // Sessions from before delivery modes host through a monthly subscription
        if (!session.delivery_mode && session.subscription_status !== "active") {
          session = await request(sessionPath() + "/subscribe", { option_id: session.selected_option_id });
          renderHosting();
          if (session.subscription_status !== "active") {
            if (session.subscription_checkout_url && !TEST) location.assign(session.subscription_checkout_url);
            return;
          }
        }
        await deployPaidModel(runId);
      },
      $("deploy-verda"),
      "deploy",
    ),
  );

  // Deliver step: download-only plans have no hosting; hosted plans deploy their paid endpoint.
  function renderHosting() {
    const mode = session?.delivery_mode;
    const option = selectedOption();
    const hosted = mode === "hosted";
    $("host-card").hidden = mode === "download";
    $("deliver-sub").textContent = mode === "download" ? "Download the weights and run them anywhere." : "Download the weights, or start your hosted endpoint.";
    for (const [id, primary] of [["deploy-verda", hosted], ["download-model", !hosted]]) {
      $(id).classList.toggle("btn-primary", primary);
      $(id).classList.toggle("btn-glass", !primary);
    }
    if (hosted && option?.request_price_usd) {
      $("host-note").textContent = `${rateText(option.request_price_usd)} with a $1 monthly minimum, billed through CREEM. Deploying starts hosting.`;
    } else if (!mode) {
      const monthly = session?.subscription_monthly_usd || option?.pricing?.monthly_subscription_price_usd;
      $("host-note").textContent = monthly ? `${money.format(monthly)}/month through CREEM.` : "A live endpoint on Verda that speaks the OpenAI API.";
    }
    if (!currentRun?.deployment) $("deploy-verda").hidden = false;
  }

  // ---------------------------------------------------------------- test mode: free navigation
  // Jumping to a step whose state does not exist yet fast-forwards the fake backend to that point.
  async function jumpTest(step) {
    if (busy || inflightBrief) return;
    if (step <= reachedStep()) return slideTo(step);
    await demoReady;
    const box = {};
    core.emit("intake:collect", box);
    const d = { prompt: "", budgetUsd: 100, ...(box.detail || {}) };
    if (d.prompt.trim().length < 10) {
      d.prompt = demoModule.SAMPLE_PROMPT;
      core.emit("task:change", { value: d.prompt, source: "app" });
    }
    hostingDefault = d.hosting ?? false;
    await action(
      "consult",
      () =>
        demo.turbo(async () => {
          if (!session) await createFromBrief(d, sigOf(d), { slide: false });
          if (step >= 2 && !session.options?.length) session = await request(sessionPath() + "/confirm-io", {});
          if (step >= 3 && !session.checkout_id) {
            renderSession();
            session = await createCheckout($("tiers").querySelector("input:checked")?.value || selectedOption().option_id, true);
          }
          if (step >= 4 && session.checkout_status !== "completed") session = await request(sessionPath() + "/sandbox-confirm?kind=training", {});
          renderSession();
          if (step >= 5 && currentRun?.status !== "completed") {
            if (!session.run_id) await startRun();
            demo.finishRun();
          }
          slideTo(step);
        }),
      null,
      "demo",
    );
  }

  // ---------------------------------------------------------------- restore
  function restoreDetail(s) {
    const r = s.request || {};
    const u = r.usage || {};
    return {
      prompt: r.prompt || "",
      budgetUsd: r.budget_usd,
      requestsPerDay: u.requests_per_day ?? null,
      inferenceBudget: u.inference_budget_usd_per_month ?? null,
    };
  }

  // Loads a stored/linked session into the flow at the right slide. Returns false when it could not be loaded.
  async function restoreSession(id, params, { open = true } = {}) {
    let gone = false;
    if (open) inflightBrief = false;
    const failure = await action(
      "brief",
      async () => {
        const path = "sessions/" + encodeURIComponent(id);
        const fresh = { cache: "no-store" };
        const returningFromCheckout = Boolean(params?.has("paid")) && !params?.has("sub_paid");
        try {
          try {
            // returning from CREEM: ask the backend to verify the payment first
            session = await request(returningFromCheckout ? path + "/checkout/status" : path, undefined, fresh);
          } catch (error) {
            if (!returningFromCheckout || error.status === 404) throw error;
            session = await request(path, undefined, fresh); // CREEM unreachable: still restore the plan
          }
        } catch (error) {
          if (error.status === 404) gone = true;
          throw error;
        }
        const detail = restoreDetail(session);
        lastSig = sigOf(detail);
        lastBrief = { requestsPerDay: detail.requestsPerDay, fileName: null };
        hostingDefault = false;
        storeId(session.session_id);
        core.emit("task:change", { value: detail.prompt, source: "app" });
        core.emit("intake:restore", detail);
        resetRunUi();
        checkoutOpen = false;
        renderSession();
        // no options -> 1; options -> 2 (3 while a checkout is pending); paid -> 4; finished run -> 5
        const paid = session.checkout_status === "completed" || Boolean(session.run_id);
        slideTo(paid ? 4 : session.checkout_id && session.checkout_status === "pending" ? 3 : session.options?.length ? 2 : 1);
        if (session.run_id) {
          let run = null;
          try {
            run = await request("runs/" + encodeURIComponent(session.run_id));
          } catch {
            /* the live stream below reports it */
          }
          if (run) applyRunState(run);
          if (!run || (run.status !== "completed" && run.status !== "failed")) watchRun(session.run_id);
        } else if (returningFromCheckout && session.checkout_status === "completed") {
          await startOrResume();
        } else if (session.checkout_status === "pending" && returningFromCheckout) {
          try {
            await verifyPayment();
            // CREEM can confirm a few seconds after the redirect
            for (let attempt = 0; session.checkout_status === "pending" && attempt < 8; attempt++) {
              await new Promise((resolve) => setTimeout(resolve, 2000));
              await verifyPayment();
            }
          } catch (error) {
            showError("payment", error.message);
          }
        }
        if (session.run_id && params?.has("sub_paid")) {
          try {
            session = await request(sessionPath() + "/subscribe/status", undefined, fresh);
            renderHosting();
            if (session.subscription_status === "active") await deployPaidModel(session.run_id);
          } catch (error) {
            showError("train", error.message);
          }
        }
        if (open) core.emit("app:open", { restore: true });
      },
      null,
      "restore",
    );
    if (failure) {
      if (gone) {
        session = null;
        storeId(null);
        resetUrl(null);
        pendingFocus = false;
      }
      emitState(true);
      core.emit("intake:error", { message: gone ? "That session link has expired. Start a new brief below." : failure });
      slideTo(0);
      core.emit("intake:focus", {});
      return false;
    }
    return true;
  }

  function stripPayParams() {
    const url = new URL(location.href);
    if (url.searchParams.has("paid") || url.searchParams.has("sub_paid")) {
      url.searchParams.delete("paid");
      url.searchParams.delete("sub_paid");
      history.replaceState(null, "", url);
    }
  }

  // ---------------------------------------------------------------- bus
  core.on("intake:submit", (d) => {
    if (d && d.source === "app") return;
    startBrief(d);
  });

  core.on("pricing:choose", (d) => {
    if (!d) return;
    preferred = TIER_TO_OPTION[d.tier] || null;
    hostingPref = Boolean(d.hosting);
    if (session?.options?.length && !session.checkout_id && !session.selected_option_id) showTiers(session.options);
  });

  // the brief is slide 0: go there (stage.js opens the panel, intake.js focuses the field)
  core.on("intake:focus", () => slideTo(0));

  core.on("app:open", async (d) => {
    if (d?.restore || session) return; // with a session, stage.js just opens the panel at the current step
    const id = storedId();
    if (id && !inflightBrief) {
      await restoreSession(id, null);
      return;
    }
    core.emit("intake:focus", {});
  });

  // ---------------------------------------------------------------- init
  if (TEST) {
    // the download is not available without a real run: a disabled-looking button, not a link
    const link = $("download-model");
    const button = el("button", link.className, link.textContent);
    button.type = "button";
    button.id = "download-model";
    button.disabled = true;
    const note = el("p", "note app__demonote", "Not available in test mode");
    link.replaceWith(button);
    button.after(note);
    cache.delete("download-model");
  }
  applySlides();
  updateNavigation();
  emitState(true);
  (async () => {
    if (TEST) return; // no status call, no session restore: the test session lives in memory only
    try {
      const st = await request("status");
      if (st.warm_gpu_worker?.env_ready) {
        $("warm-gpu-badge").hidden = false;
        $("warm-gpu-badge").textContent = `Warm ${st.warm_gpu_worker.gpu_code} ready`;
      }
    } catch {
      /* ignore initial status error */
    }
    const params = new URLSearchParams(location.search);
    const linked = params.get("session_id");
    if (linked) {
      await restoreSession(linked, params);
      stripPayParams();
    }
  })();
}
