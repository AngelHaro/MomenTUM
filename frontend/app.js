/* VerdaForge (Neon-attempt) — Kimi Planning Chat, Sample I/O Confirmation, Live CREEM Checkout & Verda SSE Client */

(() => {
  const PRESETS = {
    saas: {
      prompt:
        "Fine-tune a fast Small Language Model that classifies B2B SaaS support tickets into billing, technical_bug, security, or feature_request and returns strict JSON with category, priority, action, and confidence.",
      budget: 20,
      reqDay: 12000,
      shape: "structured_json",
      latency: 450,
    },
    medical: {
      prompt:
        "Fine-tune a clinical intake Small Language Model that extracts patient symptoms, onset duration, red-flag urgency, and recommended triage clinic into strict JSON.",
      budget: 35,
      reqDay: 4000,
      shape: "structured_json",
      latency: 700,
    },
    sql: {
      prompt:
        "Fine-tune a compact code SLM that converts FinTech compliance and fraud-monitoring questions into read-only PostgreSQL queries with safe LIMIT clauses.",
      budget: 30,
      reqDay: 2500,
      shape: "code_sql",
      latency: 900,
    },
    nda: {
      prompt:
        "Fine-tune a legal review SLM that audits mutual NDA clauses for non-compete traps, perpetual confidentiality, and uncapped indemnity risks in strict JSON.",
      budget: 45,
      reqDay: 1500,
      shape: "long_document",
      latency: 1500,
    },
  };

  const SAMPLE_SEED = [
    JSON.stringify({
      user: "We were double-charged on our 25-seat Pro invoice after switching to annual billing.",
      assistant: JSON.stringify({ category: "billing", priority: "high", action: "Refund duplicate charge", confidence: 0.96 }),
    }),
    JSON.stringify({
      user: "Can you support Okta SCIM group sync for enterprise workspaces?",
      assistant: JSON.stringify({ category: "feature_request", priority: "normal", action: "Log enterprise roadmap request", confidence: 0.94 }),
    }),
    JSON.stringify({
      user: "An unknown API token showed up in our production audit logs from an unrecognized IP.",
      assistant: JSON.stringify({ category: "security", priority: "high", action: "Escalate to SecOps and revoke token", confidence: 0.99 }),
    }),
    JSON.stringify({
      user: "Exporting >10,000 rows as CSV hangs at 90% with a 504 gateway timeout.",
      assistant: JSON.stringify({ category: "technical_bug", priority: "normal", action: "Route to Backend Eng CSV worker queue", confidence: 0.93 }),
    }),
  ].join("\n");

  const state = {
    session: null,
    run: null,
    deployment: null,
    codeLang: "curl",
    sse: null,
  };

  const $ = (id) => document.getElementById(id);
  const esc = (s) =>
    String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  const usd = (n) => `$${Number(n || 0).toFixed(2)}`;
  const pct = (n) => `${(Number(n || 0) * 100).toFixed(1)}%`;
  const fmtEta = (sec) => {
    const s = Math.max(0, Math.round(Number(sec || 0)));
    if (s === 0) return "0s";
    const m = Math.floor(s / 60);
    const r = s % 60;
    return m > 0 ? `${m}m ${r}s` : `${r}s`;
  };

  function setStep(active) {
    for (let i = 1; i <= 4; i++) {
      const el = $(`step-${i}`);
      el.classList.remove("active", "done");
      if (i < active) el.classList.add("done");
      else if (i === active) el.classList.add("active");
    }
  }

  // -------------------------------------------------------------------------
  // Status, History & Internal Verda Billing Ledger
  // -------------------------------------------------------------------------
  async function loadStatus() {
    try {
      const data = await (await fetch("/api/v1/status")).json();
      $("dot-kimi").className = `dot ${data.active_llm_provider === "verda" ? "ok" : "warn"}`;
      $("lbl-kimi").textContent =
        data.active_llm_provider === "verda"
          ? `Kimi (${data.active_llm_models.fast})`
          : `LLM: ${data.active_llm_provider}`;

      $("dot-verda").className = `dot ${data.verda_cloud_configured ? "ok" : "warn"}`;
      $("lbl-verda").textContent = data.verda_cloud_configured
        ? `Verda ${data.verda_location_code}${data.verda_balance_usd != null ? ` · ${usd(data.verda_balance_usd)}` : ""}`
        : "Verda: not configured";

      $("dot-creem").className = `dot ${data.creem_configured ? "ok" : "warn"}`;
      $("lbl-creem").textContent = data.creem_configured ? `CREEM (${data.creem_mode})` : "CREEM unavailable";

      $("dot-keenable").className = "dot ok";
      $("lbl-keenable").textContent = `Keenable (${data.keenable_mode})`;
    } catch {
      $("lbl-verda").textContent = "Server offline";
    }
  }

  async function loadHistory() {
    try {
      const runs = await (await fetch("/api/v1/runs?limit=25")).json();
      $("runs-count").textContent = String(runs.length);
      $("history-list").innerHTML = runs.length
        ? runs
            .map(
              (r) => `
          <div style="border:1px solid var(--border); border-radius:8px; padding:11px; margin-bottom:8px; cursor:pointer;" data-run-id="${esc(r.run_id)}">
            <div style="display:flex; justify-content:space-between; gap:8px;">
              <strong style="font-size:13.5px;">${esc(r.title)}</strong>
              <span class="badge ${r.status === "completed" ? "badge-emerald" : "badge-amber"}">${esc(r.status)}</span>
            </div>
            <div class="mono" style="font-size:11.5px; color:var(--ink-muted); margin-top:4px;">
              ${esc(r.model_id)} · Paid ${usd(r.fixed_price_usd)} · Verda ${usd(r.accrued_verda_usd)}
            </div>
          </div>`
            )
            .join("")
        : `<p style="font-size:13px; color:var(--ink-muted);">No fine-tuning runs yet.</p>`;

      $("history-list")
        .querySelectorAll("[data-run-id]")
        .forEach((el) => {
          el.addEventListener("click", () => openRun(el.getAttribute("data-run-id")));
        });
    } catch {
      // ignore
    }
  }

  async function loadLedger() {
    try {
      const data = await (await fetch("/api/v1/billing/ledger")).json();
      const s = data.summary || {};
      $("ledger-summary").innerHTML = `
        <div class="kpi-strip" style="grid-template-columns:1fr 1fr;">
          <div class="kpi-box"><div class="kpi-label">CREEM Collected</div><div class="kpi-value">${usd(s.collected_creem_usd)}</div><div class="kpi-sub">Fees: ${usd(s.creem_fees_usd)}</div></div>
          <div class="kpi-box"><div class="kpi-label">Verda Bill Accrued</div><div class="kpi-value">${usd(s.verda_accrued_bill_usd)}</div><div class="kpi-sub">Quoted: ${usd(s.verda_quoted_usd)}</div></div>
          <div class="kpi-box"><div class="kpi-label">Early-Stop Bonus</div><div class="kpi-value" style="color:var(--emerald);">${usd(s.early_stop_margin_bonus_usd)}</div><div class="kpi-sub">Kept as extra margin</div></div>
          <div class="kpi-box"><div class="kpi-label">Net Profit</div><div class="kpi-value" style="color:var(--emerald);">${usd(s.net_profit_usd)}</div><div class="kpi-sub">${s.jobs_count || 0} paid jobs</div></div>
        </div>
      `;
      $("ledger-rows").innerHTML = (data.entries || []).length
        ? data.entries
            .map(
              (e) => `
          <tr>
            <td><strong>${esc(e.option_label)}</strong><div class="mono" style="font-size:11px; color:var(--ink-muted);">${esc(e.creem_mode)}</div></td>
            <td class="mono">${usd(e.collected_customer_usd)}</td>
            <td class="mono">${usd(e.accrued_verda_usd)}</td>
            <td class="mono" style="color:var(--emerald); font-weight:600;">${usd(e.net_profit_usd)}</td>
          </tr>`
            )
            .join("")
        : `<tr><td colspan="4" style="color:var(--ink-muted);">No paid customer jobs recorded yet.</td></tr>`;
    } catch {
      // ignore
    }
  }

  // -------------------------------------------------------------------------
  // Step 1: Kimi Planning Session, Sample I/O Confirmation & 3 Priced Options
  // -------------------------------------------------------------------------
  function renderSession(sess) {
    state.session = sess;
    $("panel-planning").classList.remove("hidden");
    $("plan-session-title").textContent = `${sess.task_spec.title} — Kimi K3.1 Pro Architect`;
    $("plan-seed-audit").textContent = sess.seed_audit.quality_summary;
    $("session-status-badge").textContent = sess.status.replace(/_/g, " ").toUpperCase();

    // Chat transcript
    $("chat-messages").innerHTML = (sess.messages || [])
      .map(
        (m) => `
        <div class="chat-msg ${esc(m.role)}">${esc(m.content)}</div>`
      )
      .join("");
    $("chat-messages").scrollTop = $("chat-messages").scrollHeight;

    // Sample I/O Confirmation Cards
    $("sample-io-list").innerHTML = (sess.sample_io_pairs || [])
      .map(
        (p, idx) => `
        <div class="io-pair">
          <div class="io-pair-lbl">Sample #${idx + 1} · Input</div>
          <div>${esc(p.input_text)}</div>
          <div class="io-pair-lbl" style="margin-top:7px;">Expected Fine-Tuned Output</div>
          <div class="io-output">${esc(p.output_text)}</div>
          ${p.rationale ? `<div style="font-size:11.5px; color:var(--ink-muted); margin-top:4px;">${esc(p.rationale)}</div>` : ""}
        </div>`
      )
      .join("");

    $("io-confirmed-badge").classList.toggle("hidden", !sess.io_confirmed);
    $("btn-confirm-io").textContent = sess.io_confirmed
      ? "Sample I/O Confirmed ✓ (Re-generate 3 Options)"
      : "Confirm Sample I/O Format & Show 3 Priced Options ✓";

    // 3 Priced Options
    if (sess.options && sess.options.length) {
      $("options-section").classList.remove("hidden");
      if (sess.delivery_mode) $("studio-delivery").value = sess.delivery_mode;
      const hosted = $("studio-delivery").value === "hosted";
      $("options-grid").innerHTML = sess.options
        .map((opt) => {
          const p = opt.pricing;
          return `
          <article class="option-card ${opt.recommended ? "recommended" : ""}">
            <div>
              <div style="display:flex; justify-content:space-between; align-items:center; gap:8px; margin-bottom:6px;">
                <strong style="font-size:15px;">${esc(opt.label)}</strong>
                ${opt.recommended ? `<span class="badge badge-emerald">RECOMMENDED</span>` : `<span class="badge badge-muted">${opt.model_params_b}B</span>`}
              </div>
              <div class="option-price">${usd(p.fixed_customer_price_usd)} <span style="font-size:12px; font-weight:500; color:var(--ink-muted);">one-time training</span></div>
              <div class="mono" style="font-size:12px; color:var(--emerald-ink); margin:4px 0 10px;">
                ${hosted ? `$0 today. The first invoice after 30 days includes completed training. Later invoices cover hosting only: $${opt.request_price_usd.toFixed(3)}/successful request ($1 monthly minimum), estimated ${usd(Math.max(1, opt.request_price_usd * sess.request.usage.requests_per_day * 30))}/month.` : "Pay once at checkout and download the trained weights."}
              </div>

              <div class="option-specs">
                <div><strong>Model:</strong> <span class="mono">${esc(opt.model_id)}</span></div>
                <div><strong>Verda GPU:</strong> <span class="mono">${esc(opt.training_gpu)}</span> (${esc(opt.training_gpu_instance_type)})</div>
                <div><strong>Expected Acc:</strong> ${esc(opt.expected_accuracy_range)}</div>
                <div><strong>Data Plan:</strong> ${esc(opt.data_strategy)}</div>
                <div style="color:var(--ink-muted);">${esc(opt.tradeoffs)}</div>
              </div>

              <div class="price-lines" style="margin-top:10px;">
                <div class="price-line"><span>Verda GPU Compute</span><span>${usd(p.verda_training_usd)}</span></div>
                <div class="price-line"><span>Data Curation (Keenable)</span><span>${usd(p.keenable_data_usd)}</span></div>
                <div class="price-line"><span>Kimi Supervision</span><span>${usd(p.kimi_agent_usd)}</span></div>
                <div class="price-line"><span>Platform Margin (${p.platform_margin_pct}%)</span><span>${usd(p.platform_margin_usd)}</span></div>
                <div class="price-line"><span>CREEM Fee Coverage</span><span>${usd(p.creem_fee_usd)}</span></div>
              </div>
            </div>

            <button type="button" class="btn ${opt.recommended ? "btn-primary" : "btn-dark"}" data-option-id="${esc(opt.option_id)}">
              Continue to Creem checkout →
            </button>
          </article>`;
        })
        .join("");

      $("options-grid")
        .querySelectorAll("[data-option-id]")
        .forEach((btn) => {
          btn.addEventListener("click", () => startCreemCheckout(btn.getAttribute("data-option-id")));
        });
    }

    // Checkout Status Strip
    if (sess.checkout_id) {
      $("checkout-box").classList.remove("hidden");
      $("btn-open-creem").href = sess.creem_mode === "live_production" ? sess.checkout_url : null;
      const isPaid = sess.checkout_status === "completed";
      $("checkout-title").textContent = isPaid
        ? "CREEM Payment Confirmed ✓"
        : `CREEM Checkout Created (${sess.creem_mode || "live"}) — Awaiting Payment`;
      $("checkout-sub").textContent = isPaid
        ? `Checkout ${sess.checkout_id} paid. Ready to start live data curation & Verda GPU training.`
        : `Complete payment in the CREEM window, then click Verify Payment Status (or wait for return redirect).`;
      $("btn-launch-paid-run").classList.toggle("hidden", !isPaid);
    } else {
      $("checkout-box").classList.add("hidden");
    }
  }

  async function submitIntake(e) {
    e.preventDefault();
    const btn = $("btn-start-session");
    btn.disabled = true;
    btn.textContent = "Consulting Kimi K3.1 Pro...";
    try {
      const res = await fetch("/api/v1/sessions", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          prompt: $("prompt-input").value.trim(),
          budget_usd: Number($("budget-input").value) || 25,
          usage: {
            requests_per_day: Number($("req-day-input").value) || 5000,
            request_shape: $("shape-select").value,
            latency_target_ms: Number($("latency-input").value) || 600,
            own_compute_notes: $("compute-input").value.trim(),
          },
          seed_data: $("seed-textarea").value.trim() || null,
          seed_data_format: "auto",
          location_code: "FIN-01",
        }),
      });
      if (!res.ok) throw new Error(await res.text());
      const sess = await res.json();
      renderSession(sess);
      $("panel-planning").scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (err) {
      alert(`Planning failed: ${err.message}`);
    } finally {
      btn.disabled = false;
      btn.textContent = "Consult Kimi K3.1 Pro Architect →";
    }
  }

  async function sendChat(e) {
    e.preventDefault();
    if (!state.session) return;
    const msg = $("chat-input").value.trim();
    if (!msg) return;
    $("chat-input").value = "";
    $("btn-send-chat").disabled = true;
    try {
      const res = await fetch(`/api/v1/sessions/${encodeURIComponent(state.session.session_id)}/chat`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: msg, confirm_io: false }),
      });
      if (!res.ok) throw new Error(await res.text());
      renderSession(await res.json());
    } catch (err) {
      alert(`Chat error: ${err.message}`);
    } finally {
      $("btn-send-chat").disabled = false;
    }
  }

  async function confirmIO() {
    if (!state.session) return;
    const btn = $("btn-confirm-io");
    btn.disabled = true;
    btn.textContent = "Kimi pricing 3 Verda options...";
    try {
      const res = await fetch(`/api/v1/sessions/${encodeURIComponent(state.session.session_id)}/confirm-io`, {
        method: "POST",
      });
      if (!res.ok) throw new Error(await res.text());
      renderSession(await res.json());
      $("options-section").scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (err) {
      alert(`Could not generate options: ${err.message}`);
    } finally {
      btn.disabled = false;
    }
  }

  async function startCreemCheckout(optionId) {
    if (!state.session) return;
    try {
      const res = await fetch(`/api/v1/sessions/${encodeURIComponent(state.session.session_id)}/checkout`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          option_id: optionId,
          delivery_mode: $("studio-delivery").value,
        }),
      });
      if (!res.ok) throw new Error(await res.text());
      const sess = await res.json();
      if (sess.delivery_mode !== $("studio-delivery").value || sess.selected_option_id !== optionId) {
        throw new Error("Checkout could not confirm your delivery choice. Please try again.");
      }
      renderSession(sess);
      if (sess.creem_mode === "live_production" && sess.checkout_url) {
        location.assign(sess.checkout_url);
      }
    } catch (err) {
      alert(`CREEM checkout failed: ${err.message}`);
    }
  }

  async function verifyCreemPayment() {
    if (!state.session) return;
    const btn = $("btn-verify-creem");
    btn.disabled = true;
    btn.textContent = "Checking CREEM...";
    try {
      const res = await fetch(`/api/v1/sessions/${encodeURIComponent(state.session.session_id)}/checkout/status`);
      if (!res.ok) throw new Error(await res.text());
      const sess = await res.json();
      renderSession(sess);
      if (sess.checkout_status === "completed") {
        loadLedger();
      }
    } catch (err) {
      alert(`CREEM verification failed: ${err.message}`);
    } finally {
      btn.disabled = false;
      btn.textContent = "Verify Payment Status";
    }
  }

  // -------------------------------------------------------------------------
  // Step 2 & 3: Launch Paid Run & Stream Live Progress / Telemetry SSE
  // -------------------------------------------------------------------------
  async function launchPaidRun() {
    if (!state.session) return;
    const btn = $("btn-launch-paid-run");
    btn.disabled = true;
    btn.textContent = "Starting Live Verda Job...";
    try {
      const res = await fetch(`/api/v1/sessions/${encodeURIComponent(state.session.session_id)}/start`, {
        method: "POST",
      });
      if (!res.ok) throw new Error(await res.text());
      const run = await res.json();
      attachToRun(run.run_id);
      loadHistory();
    } catch (err) {
      alert(`Launch failed: ${err.message}`);
    } finally {
      btn.disabled = false;
      btn.textContent = "Payment Confirmed — Launch Live Verda Training →";
    }
  }

  async function openRun(runId) {
    $("history-drawer").classList.add("hidden");
    attachToRun(runId);
  }

  function attachToRun(runId) {
    if (state.sse) state.sse.close();
    $("panel-execution").classList.remove("hidden");
    setStep(2);

    const es = new EventSource(`/api/v1/runs/${encodeURIComponent(runId)}/stream`);
    state.sse = es;

    const handleSnapshot = (run) => {
      state.run = run;
      renderRun(run);
    };

    es.addEventListener("run_snapshot", (e) => handleSnapshot(JSON.parse(e.data)));
    es.addEventListener("progress", (e) => {
      const p = JSON.parse(e.data);
      if (state.run) {
        state.run.progress = p;
        renderProgress(p);
      }
    });
    es.addEventListener("dataset_ready", (e) => {
      const ds = JSON.parse(e.data);
      if (state.run) {
        state.run.dataset = ds;
        renderProvenance(ds, state.run.run_id);
        setStep(3);
      }
    });
    es.addEventListener("telemetry", async () => {
      const fresh = await (await fetch(`/api/v1/runs/${encodeURIComponent(runId)}`)).json();
      handleSnapshot(fresh);
    });
    es.addEventListener("run_complete", (e) => {
      handleSnapshot(JSON.parse(e.data));
      es.close();
      loadHistory();
      loadLedger();
    });
    es.addEventListener("run_failed", (e) => {
      handleSnapshot(JSON.parse(e.data));
      es.close();
      loadHistory();
    });
  }

  function renderProgress(p) {
    $("progress-status-text").textContent = p.status_text || "Running...";
    $("progress-eta-text").textContent = `${Number(p.progress_pct || 0).toFixed(0)}% · ETA ${fmtEta(p.eta_seconds)} · Elapsed ${fmtEta(p.elapsed_seconds)}`;
    $("progress-fill").style.width = `${Math.min(100, Math.max(0, Number(p.progress_pct || 0)))}%`;
  }

  function renderProvenance(ds, runId) {
    if (!ds || !ds.provenance) return;
    const pr = ds.provenance;
    $("provenance-section").classList.remove("hidden");
    $("btn-download-dataset").href = `/api/v1/runs/${encodeURIComponent(runId)}/dataset`;
    $("prov-bar").innerHTML = `
      <div class="prov-user" style="width:${pr.user_real_pct}%" title="User Seed ${pr.user_real_pct}%"></div>
      <div class="prov-ext" style="width:${pr.external_real_pct}%" title="Keenable & HF Real ${pr.external_real_pct}%"></div>
      <div class="prov-syn" style="width:${pr.synthetic_pct}%" title="Last-Resort Synthetic ${pr.synthetic_pct}%"></div>
    `;
    $("prov-legend").innerHTML = `
      <span><strong style="color:var(--emerald);">● User Seed:</strong> ${pr.user_seed_count} (${pr.user_real_pct}%)</span>
      <span><strong style="color:var(--steel);">● Keenable + HF Real:</strong> ${pr.keenable_real_count + pr.hf_real_count} (${pr.external_real_pct}%)</span>
      <span><strong style="color:var(--amber);">● Last-Resort Synthetic:</strong> ${pr.synthetic_count} (${pr.synthetic_pct}%)</span>
      <span>${esc(pr.policy_note)}</span>
    `;
  }

  function renderChart(attempts) {
    const svg = $("live-chart");
    const pts = [];
    (attempts || []).forEach((a) => {
      (a.loss_curve || []).forEach((pt) => pts.push(pt));
    });
    if (!pts.length) {
      svg.innerHTML = `<text x="380" y="105" text-anchor="middle" fill="#6c7582" font-size="13">Waiting for live Verda GPU training checkpoints...</text>`;
      return;
    }
    const W = 760, H = 210, padL = 44, padR = 44, padT = 16, padB = 24;
    const iw = W - padL - padR, ih = H - padT - padB;
    const xAt = (i) => padL + (pts.length === 1 ? iw / 2 : (i / (pts.length - 1)) * iw);
    const yAcc = (v) => padT + ih - Math.max(0, Math.min(1, v)) * ih;
    const maxL = Math.max(2.5, ...pts.map((p) => p.eval_loss || 0));
    const yLoss = (v) => padT + ih - (Math.max(0, v) / maxL) * ih;

    const accPath = pts.map((p, i) => `${i === 0 ? "M" : "L"}${xAt(i).toFixed(1)},${yAcc(p.eval_accuracy).toFixed(1)}`).join(" ");
    const lossPath = pts.map((p, i) => `${i === 0 ? "M" : "L"}${xAt(i).toFixed(1)},${yLoss(p.eval_loss).toFixed(1)}`).join(" ");

    svg.innerHTML = `
      <path d="${lossPath}" fill="none" stroke="#b45309" stroke-width="2" />
      <path d="${accPath}" fill="none" stroke="#0d7a5f" stroke-width="2.6" />
      ${pts.map((p, i) => `<circle cx="${xAt(i).toFixed(1)}" cy="${yAcc(p.eval_accuracy).toFixed(1)}" r="3.5" fill="#0d7a5f" />`).join("")}
    `;
  }

  function renderRun(run) {
    $("panel-execution").classList.remove("hidden");
    $("exec-subtitle").textContent = `${run.selected_option.model_id} · Verda ${run.selected_option.training_gpu} (${run.selected_option.training_gpu_instance_type}) · SFS ${run.sfs_output_dir}`;
    $("exec-status-badge").textContent = run.status.toUpperCase();
    renderProgress(run.progress);

    if (run.status === "curating") setStep(2);
    else if (run.status === "provisioning" || run.status === "training") setStep(3);
    else if (run.status === "completed") setStep(4);

    $("exec-kpis").innerHTML = `
      <div class="kpi-box"><div class="kpi-label">Fixed Customer Price</div><div class="kpi-value">${usd(run.selected_option.pricing.fixed_customer_price_usd)}</div><div class="kpi-sub">Paid via CREEM</div></div>
      <div class="kpi-box"><div class="kpi-label">Verda Spend Accrued</div><div class="kpi-value">${usd(run.total_accrued_verda_usd)}</div><div class="kpi-sub">Cap: ${usd(run.selected_option.pricing.verda_training_usd)}</div></div>
      <div class="kpi-box"><div class="kpi-label">Validation Accuracy</div><div class="kpi-value" style="color:var(--emerald);">${run.final_accuracy != null ? pct(run.final_accuracy) : "—"}</div><div class="kpi-sub">Target: ${pct(run.task_spec.target_accuracy)}</div></div>
      <div class="kpi-box"><div class="kpi-label">Early-Stop Savings</div><div class="kpi-value">${usd(run.early_stop_savings_usd)}</div><div class="kpi-sub">Extra platform margin</div></div>
    `;

    if (run.dataset) renderProvenance(run.dataset, run.run_id);
    renderChart(run.attempts);

    if (run.kimi_decisions && run.kimi_decisions.length) {
      $("kimi-decisions-wrap").classList.remove("hidden");
      $("kimi-decisions-list").innerHTML = run.kimi_decisions
        .map(
          (d) => `<div class="decision-item"><strong class="mono">${esc(d.action)} (${esc(d.stage)})</strong><div>${esc(d.reasoning)}</div></div>`
        )
        .join("");
    }

    if (run.status === "completed") {
      $("panel-delivery").classList.remove("hidden");
      $("delivery-subtitle").textContent = `Trained ${run.selected_option.model_id} on Verda ${run.selected_option.training_gpu} · SFS weights at ${run.sfs_output_dir}`;
      $("btn-download-weights").href = `/api/v1/runs/${encodeURIComponent(run.run_id)}/download`;
      if (run.deployment) renderDeployment(run.deployment);
    }
  }

  // -------------------------------------------------------------------------
  // Step 4: Managed One-Click Deploy to Verda Serverless Containers
  // -------------------------------------------------------------------------
  function buildCode(dep, lang) {
    const sample = $("play-input").value.trim() || "Urgent: Production webhooks returning 504 after SSO rotation.";
    if (lang === "curl") {
      return `curl -X POST "${dep.chat_completions_url}" \\\n  -H "Authorization: Bearer ${dep.api_key}" \\\n  -H "Content-Type: application/json" \\\n  -d '{"model":"${dep.model_name}","messages":[{"role":"user","content":${JSON.stringify(sample)}}]}'`;
    }
    if (lang === "python") {
      return `from openai import OpenAI\n\nclient = OpenAI(base_url="${dep.customer_endpoint_url}/v1", api_key="${dep.api_key}")\nresp = client.chat.completions.create(\n    model="${dep.model_name}",\n    messages=[{"role": "user", "content": ${JSON.stringify(sample)}}],\n)\nprint(resp.choices[0].message.content)`;
    }
    if (lang === "js") {
      return `const res = await fetch("${dep.chat_completions_url}", {\n  method: "POST",\n  headers: { "Authorization": "Bearer ${dep.api_key}", "Content-Type": "application/json" },\n  body: JSON.stringify({ model: "${dep.model_name}", messages: [{ role: "user", content: ${JSON.stringify(sample)} }] })\n});\nconsole.log(await res.json());`;
    }
    return JSON.stringify(dep.verda_container_payload || {}, null, 2);
  }

  function renderDeployment(dep) {
    state.deployment = dep;
    $("endpoint-panel").classList.remove("hidden");
    $("dep-badge").textContent = `VERDA SERVERLESS CONTAINER · ${dep.status.toUpperCase()}`;
    $("dep-title").textContent = `${dep.deployment_name} (${dep.base_model_id})`;
    $("dep-meta").textContent = `Verda ${dep.gpu_type} ($${dep.gpu_hourly_usd.toFixed(2)}/hr · replicas ${dep.min_replicas}-${dep.max_replicas}) · SFS: ${dep.sfs_weights_path}`;
    $("dep-console-link").href = dep.verda_console_url;
    $("dep-url-input").value = dep.chat_completions_url;
    $("dep-key-input").value = dep.api_key;
    $("dep-code").textContent = buildCode(dep, state.codeLang);
  }

  async function deployToVerda() {
    if (!state.run) return;
    if (state.session?.subscription_status !== "active") {
      location.assign("/?session_id=" + encodeURIComponent(state.run.session_id));
      return;
    }
    const btn = $("btn-deploy-verda");
    btn.disabled = true;
    btn.textContent = "Deploying Live on Verda...";
    try {
      const res = await fetch(`/api/v1/runs/${encodeURIComponent(state.run.run_id)}/deploy`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          min_replicas: $("chk-scale-zero").checked ? 0 : 1,
          max_replicas: 2,
          is_spot: $("chk-spot-serve").checked,
        }),
      });
      if (!res.ok) throw new Error(await res.text());
      renderDeployment(await res.json());
      loadHistory();
    } catch (err) {
      alert(`Verda deployment error: ${err.message}`);
    } finally {
      btn.disabled = false;
      btn.textContent = "Deploy to Verda →";
    }
  }

  async function testEndpoint() {
    if (!state.deployment) return;
    const msg = $("play-input").value.trim();
    if (!msg) return;
    const out = $("play-output");
    out.classList.remove("hidden");
    out.textContent = "Calling live Verda Serverless Container...";
    try {
      const res = await fetch(`/api/v1/deployments/${encodeURIComponent(state.deployment.deployment_id)}/v1/chat/completions`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${state.deployment.api_key}`,
        },
        body: JSON.stringify({
          model: state.deployment.model_name,
          messages: [{ role: "user", content: msg }],
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      out.textContent = data.choices?.[0]?.message?.content || JSON.stringify(data, null, 2);
    } catch (err) {
      out.textContent = `Error: ${err.message}`;
    }
  }

  // -------------------------------------------------------------------------
  // Wire UI Controls & URL Return Handling (?session_id=...&paid=1)
  // -------------------------------------------------------------------------
  document.querySelectorAll(".preset-btn").forEach((b) => {
    b.addEventListener("click", () => {
      const p = PRESETS[b.getAttribute("data-preset")];
      if (!p) return;
      $("prompt-input").value = p.prompt;
      $("budget-input").value = String(p.budget);
      $("req-day-input").value = String(p.reqDay);
      $("shape-select").value = p.shape;
      $("latency-input").value = String(p.latency);
    });
  });

  const updateSeedCount = () => {
    const raw = $("seed-textarea").value.trim();
    const n = raw ? raw.split(/\r?\n/).filter((l) => l.trim()).length : 0;
    $("seed-count-pill").textContent = `${n} seed row${n === 1 ? "" : "s"}`;
  };

  $("btn-toggle-seed").addEventListener("click", () => $("seed-box").classList.toggle("hidden"));
  $("seed-textarea").addEventListener("input", updateSeedCount);
  $("seed-file-input").addEventListener("change", async (e) => {
    const f = e.target.files?.[0];
    if (!f) return;
    $("seed-textarea").value = await f.text();
    updateSeedCount();
  });
  $("btn-load-sample-seed").addEventListener("click", () => {
    $("seed-textarea").value = SAMPLE_SEED;
    updateSeedCount();
  });
  $("btn-clear-seed").addEventListener("click", () => {
    $("seed-textarea").value = "";
    $("seed-file-input").value = "";
    updateSeedCount();
  });

  $("intake-form").addEventListener("submit", submitIntake);
  $("chat-form").addEventListener("submit", sendChat);
  $("btn-confirm-io").addEventListener("click", confirmIO);
  $("studio-delivery").addEventListener("change", () => renderSession({...state.session, delivery_mode: null}));
  $("btn-verify-creem").addEventListener("click", verifyCreemPayment);
  $("btn-launch-paid-run").addEventListener("click", launchPaidRun);
  $("btn-deploy-verda").addEventListener("click", deployToVerda);
  $("btn-play-send").addEventListener("click", testEndpoint);

  $("btn-show-key").addEventListener("click", () => {
    const inp = $("dep-key-input");
    const masked = inp.type === "password";
    inp.type = masked ? "text" : "password";
    $("btn-show-key").textContent = masked ? "Hide" : "Show";
  });
  $("btn-copy-url").addEventListener("click", () => navigator.clipboard.writeText($("dep-url-input").value));
  $("btn-copy-key").addEventListener("click", () => navigator.clipboard.writeText($("dep-key-input").value));

  document.querySelectorAll(".code-tab").forEach((t) => {
    t.addEventListener("click", () => {
      document.querySelectorAll(".code-tab").forEach((x) => x.classList.remove("active"));
      t.classList.add("active");
      state.codeLang = t.getAttribute("data-lang");
      if (state.deployment) $("dep-code").textContent = buildCode(state.deployment, state.codeLang);
    });
  });

  $("btn-open-ledger").addEventListener("click", () => {
    loadLedger();
    $("ledger-drawer").classList.remove("hidden");
  });
  $("btn-close-ledger").addEventListener("click", () => $("ledger-drawer").classList.add("hidden"));
  $("btn-open-history").addEventListener("click", () => {
    loadHistory();
    $("history-drawer").classList.remove("hidden");
  });
  $("btn-close-history").addEventListener("click", () => $("history-drawer").classList.add("hidden"));

  // Check if returning from CREEM Checkout (?session_id=...&paid=1)
  async function checkReturnParams() {
    const params = new URLSearchParams(window.location.search);
    const sid = params.get("session_id");
    if (!sid) return;
    try {
      const res = await fetch(`/api/v1/sessions/${encodeURIComponent(sid)}/checkout/status`);
      if (res.ok) {
        const sess = await res.json();
        renderSession(sess);
        if (sess.run_id) attachToRun(sess.run_id);
      }
    } catch {
      // ignore
    }
  }

  loadStatus();
  loadHistory();
  checkReturnParams();
})();
