/* VerdaForge Studio — Live SSE Orchestration, SVG Telemetry & Verda Deployment Client */

(() => {
  const PRESETS = {
    saas: {
      prompt:
        "Fine-tune a fast SLM that classifies B2B SaaS customer support tickets into billing, technical_bug, security, or feature_request and returns a strict JSON object with category, priority, domain, action, and confidence.",
      budget: 20,
      testInput:
        "Urgent: Our production API webhooks started returning HTTP 504 timeouts right after our SSO certificate rotation.",
    },
    medical: {
      prompt:
        "Fine-tune a clinical intake Small Language Model that extracts patient symptoms, duration, red-flag urgency level, and recommended triage department into structured JSON for outpatient nurses.",
      budget: 35,
      testInput:
        "Patient reports 3 days of worsening chest tightness when climbing stairs plus mild dizziness since this morning.",
    },
    sql: {
      prompt:
        "Fine-tune a compact code SLM that translates natural-language FinTech compliance and fraud-monitoring questions into read-only PostgreSQL queries with safe LIMIT clauses.",
      budget: 25,
      testInput:
        "Show all accounts with more than 5 international wire transfers over $10,000 in the last 48 hours.",
    },
    nda: {
      prompt:
        "Fine-tune a legal review SLM that audits mutual NDA clauses for non-compete traps, perpetual confidentiality, and one-sided indemnity risks, outputting structured JSON findings.",
      budget: 40,
      testInput:
        "Receiving Party agrees not to engage in any competing software line for 5 years worldwide and indemnifies Disclosing Party without cap.",
    },
  };

  const SAMPLE_SEED_JSONL = [
    JSON.stringify({
      user: "We were billed twice for our 25-seat Pro plan after switching from monthly to annual billing.",
      assistant: JSON.stringify({
        category: "billing",
        priority: "high",
        domain: "Support & Triage Operations",
        action: "Verify duplicate Stripe invoice and issue immediate prorated refund.",
        confidence: 0.96,
      }),
    }),
    JSON.stringify({
      user: "Can you add SAML group sync with Okta for automatic role provisioning?",
      assistant: JSON.stringify({
        category: "feature_request",
        priority: "normal",
        domain: "Support & Triage Operations",
        action: "Log Okta SCIM/SAML group-sync request against Enterprise roadmap.",
        confidence: 0.94,
      }),
    }),
    JSON.stringify({
      user: "An unrecognized API token appeared in our workspace audit logs from an external IP.",
      assistant: JSON.stringify({
        category: "security",
        priority: "high",
        domain: "Support & Triage Operations",
        action: "Escalate immediately to Security Incident Response and revoke active tokens.",
        confidence: 0.99,
      }),
    }),
    JSON.stringify({
      user: "Exporting more than 10,000 rows as CSV causes the dashboard worker to hang at 90%.",
      assistant: JSON.stringify({
        category: "technical_bug",
        priority: "normal",
        domain: "Support & Triage Operations",
        action: "Route to Backend Eng with reproduction steps for async CSV export memory limit.",
        confidence: 0.93,
      }),
    }),
  ].join("\n");

  const state = {
    currentRunId: null,
    currentRun: null,
    trials: [],
    deployment: null,
    activeCodeLang: "curl",
    isRunning: false,
    previewTimer: null,
  };

  // DOM helpers
  const $ = (id) => document.getElementById(id);
  const esc = (s) =>
    String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");

  const fmtUsd = (n) => `$${Number(n || 0).toFixed(2)}`;
  const fmtPct = (n) => `${(Number(n || 0) * 100).toFixed(1)}%`;
  const fmtDur = (sec) => {
    const s = Math.round(Number(sec || 0));
    if (s < 60) return `${s}s`;
    const m = Math.floor(s / 60);
    const r = s % 60;
    return `${m}m ${r}s`;
  };

  // ---------------------------------------------------------------------------
  // System Status & History Bootstrap
  // ---------------------------------------------------------------------------
  async function loadStatus() {
    try {
      const res = await fetch("/api/v1/status");
      const data = await res.json();
      $("dot-verda").className = `dot ${data.verda_cloud_configured ? "ok" : "warn"}`;
      $("lbl-verda").textContent = data.verda_cloud_configured
        ? `Verda Live (${data.verda_location_code})`
        : `Verda Sandbox (${data.verda_location_code})`;

      $("dot-keenable").className = "dot ok";
      $("lbl-keenable").textContent = `Keenable (${data.keenable_mode})`;

      $("dot-llm").className = `dot ${data.active_llm_provider !== "heuristic" ? "ok" : "warn"}`;
      $("lbl-llm").textContent = `Agent: ${data.active_llm_provider}`;
    } catch {
      $("lbl-verda").textContent = "Backend offline";
    }
  }

  async function loadHistory() {
    try {
      const res = await fetch("/api/v1/runs?limit=25");
      const runs = await res.json();
      $("history-count").textContent = String(runs.length);
      const list = $("history-list");
      if (!runs.length) {
        list.innerHTML = `<p style="font-size:13px; color:var(--ink-muted);">No fine-tuning runs yet. Launch your first SLM above.</p>`;
        return;
      }
      list.innerHTML = runs
        .map(
          (r) => `
        <div class="history-item" data-run-id="${esc(r.run_id)}">
          <div style="display:flex; justify-content:space-between; gap:8px; align-items:center;">
            <strong style="font-size:14px;">${esc(r.title)}</strong>
            ${r.deployed ? `<span class="badge badge-emerald">DEPLOYED</span>` : `<span class="badge badge-muted">${esc(r.status)}</span>`}
          </div>
          <div class="mono" style="font-size:11.5px; color:var(--ink-muted); margin-top:4px;">
            ${esc(r.final_model_id || "—")} · Acc ${r.final_accuracy != null ? fmtPct(r.final_accuracy) : "—"} · ${fmtUsd(r.spent_usd)} / ${fmtUsd(r.budget_usd)}
          </div>
        </div>`
        )
        .join("");

      list.querySelectorAll(".history-item").forEach((el) => {
        el.addEventListener("click", () => {
          const rid = el.getAttribute("data-run-id");
          if (rid) openSavedRun(rid);
        });
      });
    } catch {
      // non-fatal
    }
  }

  async function openSavedRun(runId) {
    $("history-drawer").classList.add("hidden");
    const res = await fetch(`/api/v1/runs/${encodeURIComponent(runId)}`);
    if (!res.ok) return;
    const run = await res.json();
    renderFullRun(run);
  }

  // ---------------------------------------------------------------------------
  // Live Budget Preview before launching
  // ---------------------------------------------------------------------------
  async function updatePlanPreview() {
    const prompt = $("prompt-input").value.trim() || PRESETS.saas.prompt;
    const budget = Number($("budget-number").value) || 20;
    const sizePref = $("size-pref").value;
    const hasSeed = $("seed-textarea").value.trim().length > 0;
    try {
      const res = await fetch("/api/v1/runs/plan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          prompt,
          budget_usd: Math.max(2, Math.min(500, budget)),
          size_preference: sizePref,
          has_seed_data: hasSeed,
        }),
      });
      if (!res.ok) return;
      const data = await res.json();
      const p = data.budget_plan;
      $("plan-preview-strip").innerHTML = `
        <span><strong>Exploration:</strong> <span class="mono">${fmtUsd(p.exploration_usd)}</span> (${p.planned_exploration_trials} pilots on Verda Spot ${esc(p.recommended_gpu)})</span>
        <span><strong>Final Run:</strong> <span class="mono">${fmtUsd(p.final_training_usd)}</span> (${esc(p.final_gpu)})</span>
        <span><strong>Data:</strong> <span class="mono">${fmtUsd(p.data_curation_usd)}</span></span>
      `;
    } catch {
      // ignore preview errors
    }
  }

  function schedulePreview() {
    clearTimeout(state.previewTimer);
    state.previewTimer = setTimeout(updatePlanPreview, 200);
  }

  function updateSeedRowCount() {
    const raw = $("seed-textarea").value.trim();
    if (!raw) {
      $("seed-count-pill").textContent = "0 seed rows";
      return;
    }
    const lines = raw.split(/\r?\n/).filter((l) => l.trim().length > 0);
    $("seed-count-pill").textContent = `${lines.length} seed row${lines.length === 1 ? "" : "s"} attached`;
  }

  // ---------------------------------------------------------------------------
  // Stepper & Live Banner Helpers
  // ---------------------------------------------------------------------------
  function setStep(activeStep) {
    for (let i = 1; i <= 5; i++) {
      const el = $(`step-${i}`);
      el.classList.remove("active", "done");
      if (i < activeStep) el.classList.add("done");
      else if (i === activeStep) el.classList.add("active");
    }
  }

  function setBanner(text, visible = true) {
    $("live-banner-text").textContent = text;
    $("live-banner").classList.toggle("hidden", !visible);
  }

  // ---------------------------------------------------------------------------
  // Renderers
  // ---------------------------------------------------------------------------
  function renderBudget(budget, taskSpec) {
    if (taskSpec) {
      $("run-title-heading").textContent = taskSpec.title;
      $("run-meta-subtitle").textContent = `${taskSpec.domain} · ${taskSpec.task_type} · output: ${taskSpec.output_format} · metric: ${taskSpec.eval_metric}`;
    }
    $("budget-spent-big").textContent = `${fmtUsd(budget.spent_usd)} / ${fmtUsd(budget.total_budget_usd)}`;
    $("budget-remaining-lbl").textContent = `${fmtUsd(budget.remaining_usd)} remaining under hard cap`;

    const total = Math.max(0.01, budget.total_budget_usd);
    const wData = ((budget.data_curation_usd / total) * 100).toFixed(1);
    const wExp = ((budget.exploration_usd / total) * 100).toFixed(1);
    const wFin = ((budget.final_training_usd / total) * 100).toFixed(1);
    const wRes = ((budget.reserve_usd / total) * 100).toFixed(1);

    $("budget-bar").innerHTML = `
      <div class="seg-data" style="width:${wData}%" title="Data Curation ${fmtUsd(budget.data_curation_usd)}"></div>
      <div class="seg-explore" style="width:${wExp}%" title="Exploration ${fmtUsd(budget.exploration_usd)}"></div>
      <div class="seg-final" style="width:${wFin}%" title="Final Training ${fmtUsd(budget.final_training_usd)}"></div>
      <div class="seg-reserve" style="width:${wRes}%" title="Safety Reserve ${fmtUsd(budget.reserve_usd)}"></div>
    `;

    $("budget-legend").innerHTML = `
      <span class="legend-item"><span class="swatch seg-data"></span>Data Curation: <strong class="mono">${fmtUsd(budget.data_curation_usd)}</strong></span>
      <span class="legend-item"><span class="swatch seg-explore"></span>Exploration (${budget.planned_exploration_trials} pilots): <strong class="mono">${fmtUsd(budget.exploration_usd)}</strong> (${budget.exploration_pct}%)</span>
      <span class="legend-item"><span class="swatch seg-final"></span>Final Training Run: <strong class="mono">${fmtUsd(budget.final_training_usd)}</strong> (${budget.exploitation_pct}%)</span>
      <span class="legend-item"><span class="swatch seg-reserve"></span>Safety Reserve: <strong class="mono">${fmtUsd(budget.reserve_usd)}</strong></span>
    `;

    $("budget-rationale").textContent = budget.rationale;

    const ledger = budget.ledger || [];
    $("ledger-tbody").innerHTML = ledger.length
      ? ledger
          .map(
            (e) => `
          <tr>
            <td><span class="badge ${e.phase === "final_training" ? "badge-emerald" : e.phase === "exploration" ? "badge-amber" : "badge-steel"}">${esc(e.phase)}</span></td>
            <td>${esc(e.description)}</td>
            <td class="mono">${esc(e.gpu_type || "—")}</td>
            <td class="mono">${e.duration_sec ? fmtDur(e.duration_sec) : "—"}</td>
            <td class="mono" style="font-weight:600;">${fmtUsd(e.cost_usd)}</td>
          </tr>`
          )
          .join("")
      : `<tr><td colspan="5" style="color:var(--ink-muted);">Budget planned; spend will stream as each stage runs.</td></tr>`;
  }

  function renderDataset(dataset, runId) {
    $("panel-data").classList.remove("hidden");
    $("data-notes").textContent = dataset.enrichment_notes || "Dataset ready.";
    if (runId) {
      $("btn-download-dataset").href = `/api/v1/runs/${encodeURIComponent(runId)}/dataset`;
      $("btn-download-dataset").classList.remove("hidden");
    }

    $("data-kpis").innerHTML = `
      <div class="kpi-box">
        <div class="kpi-label">Total Examples</div>
        <div class="kpi-value">${dataset.total_samples}</div>
        <div class="kpi-sub">${dataset.train_count} train · ${dataset.val_count} held-out val</div>
      </div>
      <div class="kpi-box">
        <div class="kpi-label">User Seed Data</div>
        <div class="kpi-value">${dataset.user_seed_count}</div>
        <div class="kpi-sub">${dataset.enrichment_mode === "seed_enriched" ? "Preserved & enriched" : "Curated from prompt"}</div>
      </div>
      <div class="kpi-box">
        <div class="kpi-label">Keenable Grounded</div>
        <div class="kpi-value">${dataset.keenable_count}</div>
        <div class="kpi-sub">${(dataset.keenable_sources || []).length} web pages fetched</div>
      </div>
      <div class="kpi-box">
        <div class="kpi-label">Hard-Example Patches</div>
        <div class="kpi-value">${dataset.patch_count}</div>
        <div class="kpi-sub">Added from error analysis</div>
      </div>
    `;

    const sources = dataset.keenable_sources || [];
    const hfRefs = dataset.hf_datasets || [];
    if (sources.length || hfRefs.length) {
      $("keenable-sources-wrap").classList.remove("hidden");
      $("sources-grid").innerHTML = [
        ...sources.map(
          (s) => `
          <div class="source-item">
            <span class="badge badge-steel" style="margin-bottom:4px;">Keenable Web</span>
            <a href="${esc(s.url)}" target="_blank" rel="noopener noreferrer">${esc(s.title)}</a>
            <div class="source-snippet">${esc(s.snippet)}</div>
          </div>`
        ),
        ...hfRefs.map(
          (h) => `
          <div class="source-item">
            <span class="badge badge-muted" style="margin-bottom:4px;">HF Dataset Ref</span>
            <a href="${esc(h.url)}" target="_blank" rel="noopener noreferrer">${esc(h.dataset_id)}</a>
            <div class="source-snippet mono">${h.downloads.toLocaleString()} downloads · ${esc((h.tags || []).slice(0, 3).join(", "))}</div>
          </div>`
        ),
      ].join("");
    }

    $("samples-tbody").innerHTML = (dataset.preview_samples || [])
      .map(
        (s) => `
      <tr>
        <td>
          <span class="badge ${s.split === "val" ? "badge-amber" : "badge-muted"}">${esc(s.split)}</span>
          <div class="mono" style="font-size:11px; color:var(--ink-muted); margin-top:4px;">${esc(s.source)}</div>
        </td>
        <td>${esc(s.user)}</td>
        <td class="mono" style="font-size:12px;">${esc(s.assistant)}</td>
      </tr>`
      )
      .join("");
  }

  function renderChart(trials) {
    const svg = $("metrics-chart");
    const points = [];
    trials.forEach((t) => {
      (t.loss_curve || []).forEach((pt) => {
        points.push({
          label: `${t.phase === "final" ? "F" : "E"}${t.trial_number}`,
          acc: pt.eval_accuracy * 100,
          loss: pt.eval_loss,
          phase: t.phase,
        });
      });
    });

    if (!points.length) {
      svg.innerHTML = `<text x="380" y="110" text-anchor="middle" fill="#6c7582" font-size="13">Waiting for Verda training metrics...</text>`;
      return;
    }

    const W = 760;
    const H = 220;
    const padL = 44;
    const padR = 44;
    const padT = 18;
    const padB = 28;
    const innerW = W - padL - padR;
    const innerH = H - padT - padB;

    const xAt = (i) => padL + (points.length === 1 ? innerW / 2 : (i / (points.length - 1)) * innerW);
    const yAcc = (v) => padT + innerH - (Math.max(0, Math.min(100, v)) / 100) * innerH;
    const maxLoss = Math.max(2.6, ...points.map((p) => p.loss));
    const yLoss = (v) => padT + innerH - (Math.max(0, v) / maxLoss) * innerH;

    const accPath = points
      .map((p, i) => `${i === 0 ? "M" : "L"}${xAt(i).toFixed(1)},${yAcc(p.acc).toFixed(1)}`)
      .join(" ");
    const lossPath = points
      .map((p, i) => `${i === 0 ? "M" : "L"}${xAt(i).toFixed(1)},${yLoss(p.loss).toFixed(1)}`)
      .join(" ");

    const gridLines = [25, 50, 75, 100]
      .map((pct) => {
        const y = yAcc(pct).toFixed(1);
        return `
          <line x1="${padL}" y1="${y}" x2="${W - padR}" y2="${y}" stroke="#e3e5e8" stroke-dasharray="3 3" />
          <text x="${padL - 8}" y="${Number(y) + 4}" text-anchor="end" font-size="10.5" fill="#6c7582" font-family="JetBrains Mono">${pct}%</text>
        `;
      })
      .join("");

    // Phase divider if final trial exists
    const finalIdx = points.findIndex((p) => p.phase === "final");
    const divider =
      finalIdx > 0
        ? `<line x1="${xAt(finalIdx).toFixed(1)}" y1="${padT}" x2="${xAt(finalIdx).toFixed(1)}" y2="${H - padB}" stroke="#0d7a5f" stroke-dasharray="4 4" />
           <text x="${(xAt(finalIdx) + 6).toFixed(1)}" y="${padT + 12}" font-size="10.5" fill="#0d7a5f" font-weight="600" font-family="JetBrains Mono">FINAL RUN</text>`
        : "";

    const dots = points
      .map(
        (p, i) => `
      <circle cx="${xAt(i).toFixed(1)}" cy="${yAcc(p.acc).toFixed(1)}" r="3.5" fill="#0d7a5f" />
      <circle cx="${xAt(i).toFixed(1)}" cy="${yLoss(p.loss).toFixed(1)}" r="3" fill="#b45309" />
    `
      )
      .join("");

    svg.innerHTML = `
      ${gridLines}
      ${divider}
      <path d="${lossPath}" fill="none" stroke="#b45309" stroke-width="2" stroke-opacity="0.85" />
      <path d="${accPath}" fill="none" stroke="#0d7a5f" stroke-width="2.6" />
      ${dots}
      <text x="${W - padR + 8}" y="${padT + 6}" font-size="10" fill="#b45309" font-family="JetBrains Mono">Loss ${maxLoss.toFixed(1)}</text>
      <text x="${W - padR + 8}" y="${H - padB + 4}" font-size="10" fill="#b45309" font-family="JetBrains Mono">0.0</text>
    `;
  }

  function renderTrials(trials) {
    $("panel-training").classList.remove("hidden");
    renderChart(trials);

    const stack = $("trials-stack");
    stack.innerHTML = trials
      .map((t) => {
        const isFinal = t.phase === "final";
        const ev = t.evaluation;
        const hp = t.hyperparams;
        const mod = t.modification;
        return `
        <article class="trial-card ${isFinal ? "final-winner" : ""}">
          <div class="trial-top">
            <div>
              <span class="badge ${isFinal ? "badge-emerald" : "badge-amber"}" style="margin-bottom:6px;">
                ${isFinal ? "FINAL PRODUCTION RUN · EXPLOITATION" : `EXPLORATION PILOT #${t.trial_number}`}
              </span>
              <div class="trial-model">${esc(t.model_id)} <span style="color:var(--ink-muted); font-weight:500;">(${t.model_params_b}B)</span></div>
            </div>
            <div style="text-align:right;">
              <div class="mono" style="font-size:20px; font-weight:700; color:${isFinal ? "var(--emerald)" : "var(--ink)"};">
                ${fmtPct(ev.accuracy)}
              </div>
              <div class="mono" style="font-size:12px; color:var(--emerald-ink);">
                +${(ev.gain_over_baseline * 100).toFixed(1)}% vs base (${fmtPct(ev.baseline_accuracy)})
              </div>
            </div>
          </div>

          <div class="trial-meta">
            <span>Verda GPU: <strong>${esc(t.gpu_type)}</strong> (${t.is_spot ? "Spot" : "On-Demand"} $${t.gpu_hourly_usd.toFixed(2)}/hr)</span>
            <span>LoRA: r=${hp.lora_r} · α=${hp.lora_alpha} · lr=${hp.learning_rate} · ${hp.epochs} ep</span>
            <span>Eval Loss: ${ev.eval_loss.toFixed(3)} · F1: ${fmtPct(ev.f1_score)} · ${ev.tokens_per_sec} tok/s</span>
            <span>Cost: <strong>${fmtUsd(t.cost_usd)}</strong> (${fmtDur(t.duration_sec)})</span>
          </div>

          ${
            ev.failure_modes && ev.failure_modes.length
              ? `<div style="font-size:12.5px; color:var(--ink-secondary);">
                   <strong>Validation Diagnostics:</strong>
                   <ul class="failure-list">${ev.failure_modes.map((m) => `<li>${esc(m)}</li>`).join("")}</ul>
                 </div>`
              : ""
          }

          ${
            mod
              ? `<div class="agent-decision">
                   <strong>Agent Modification → ${esc(mod.decision.replace(/_/g, " "))}${mod.new_hard_examples_added ? ` (+${mod.new_hard_examples_added} hard examples)` : ""}</strong>
                   <div>${esc(mod.reasoning)}</div>
                 </div>`
              : ""
          }
        </article>`;
      })
      .join("");

    // Render Before vs After comparison from latest trial
    const latest = trials[trials.length - 1];
    if (latest && latest.evaluation && (latest.evaluation.sample_predictions || []).length) {
      $("eval-diff-wrap").classList.remove("hidden");
      $("eval-diff-tbody").innerHTML = latest.evaluation.sample_predictions
        .map(
          (p) => `
        <tr>
          <td>${esc(p.input_text)}</td>
          <td>
            <span class="badge ${p.correct_base ? "badge-emerald" : "badge-muted"}" style="margin-bottom:4px;">${p.correct_base ? "PASS" : "MISS"}</span>
            <div class="mono" style="font-size:11.5px; color:var(--ink-secondary);">${esc(p.base_model_output)}</div>
          </td>
          <td>
            <span class="badge ${p.correct_finetuned ? "badge-emerald" : "badge-amber"}" style="margin-bottom:4px;">${p.correct_finetuned ? "PASS" : "PARTIAL"}</span>
            <div class="mono" style="font-size:11.5px; color:var(--ink);">${esc(p.finetuned_output)}</div>
          </td>
        </tr>`
        )
        .join("");

      if (latest.phase === "final") {
        $("winning-acc-badge").textContent = `FINAL ACCURACY ${fmtPct(latest.evaluation.accuracy)}`;
        $("winning-acc-badge").classList.remove("hidden");
      }
    }
  }

  function renderDelivery(run) {
    $("panel-delivery").classList.remove("hidden");
    $("delivery-summary").textContent = run.executive_summary || "";
    $("btn-download-weights").href = `/api/v1/runs/${encodeURIComponent(run.run_id)}/download`;
    const kb = Math.max(1, Math.round((run.artifact_size_bytes || 0) / 1024));
    $("btn-download-weights").textContent = `Download Weights Bundle (.zip · ${kb} KB)`;
    $("artifact-files").innerHTML = (run.artifact_files || [])
      .map((f) => `<span class="file-pill">${esc(f)}</span>`)
      .join("");

    if (run.deployment) {
      renderDeployment(run.deployment);
    } else {
      $("endpoint-panel").classList.add("hidden");
    }
  }

  function buildCodeSnippet(dep, lang) {
    const samplePrompt =
      $("playground-input").value.trim() ||
      "Urgent: Our production API returned 504 errors after upgrading our workspace plan.";

    if (lang === "curl") {
      return `curl -X POST "${dep.chat_completions_url}" \\
  -H "Authorization: Bearer ${dep.api_key}" \\
  -H "Content-Type: application/json" \\
  -d '{
    "model": "${dep.model_name}",
    "messages": [
      {"role": "user", "content": ${JSON.stringify(samplePrompt)}}
    ]
  }'`;
    }
    if (lang === "python") {
      return `from openai import OpenAI

client = OpenAI(
    base_url="${dep.endpoint_url}/v1",
    api_key="${dep.api_key}",
)

resp = client.chat.completions.create(
    model="${dep.model_name}",
    messages=[{"role": "user", "content": ${JSON.stringify(samplePrompt)}}],
)
print(resp.choices[0].message.content)`;
    }
    if (lang === "js") {
      return `const res = await fetch("${dep.chat_completions_url}", {
  method: "POST",
  headers: {
    "Authorization": "Bearer ${dep.api_key}",
    "Content-Type": "application/json",
  },
  body: JSON.stringify({
    model: "${dep.model_name}",
    messages: [{ role: "user", content: ${JSON.stringify(samplePrompt)} }],
  }),
});
const data = await res.json();
console.log(data.choices[0].message.content);`;
    }
    return JSON.stringify(dep.verda_container_payload || {}, null, 2);
  }

  function renderDeployment(dep) {
    state.deployment = dep;
    $("endpoint-panel").classList.remove("hidden");
    $("dep-status-badge").textContent =
      dep.execution_mode === "live" ? "LIVE ON VERDA SERVERLESS CONTAINERS" : "READY · VERDA SERVERLESS ENDPOINT";
    $("dep-title").textContent = `${dep.deployment_name} (${dep.base_model_id})`;
    $("dep-meta").textContent = `Verda GPU: ${dep.gpu_type} ($${dep.gpu_hourly_usd.toFixed(2)}/hr · replicas ${dep.min_replicas}–${dep.max_replicas}) · OpenAI-compatible vLLM`;
    $("dep-console-link").href = dep.verda_console_url || "https://console.verda.com/containers";
    $("dep-endpoint-input").value = dep.chat_completions_url;
    $("dep-apikey-input").value = dep.api_key;
    $("dep-apikey-input").type = "password";
    $("btn-reveal-key").textContent = "Show";
    $("dep-code-block").textContent = buildCodeSnippet(dep, state.activeCodeLang);

    if (!$("playground-input").value.trim()) {
      $("playground-input").value =
        "Urgent: Our SSO rotation broke production webhook authentication with HTTP 401 errors.";
    }
  }

  function renderFullRun(run) {
    state.currentRunId = run.run_id;
    state.currentRun = run;
    state.trials = run.trials || [];
    $("workspace").classList.remove("hidden");
    setBanner("", false);
    setStep(6);
    renderBudget(run.budget, run.task_spec);
    renderDataset(run.dataset, run.run_id);
    renderTrials(run.trials || []);
    renderDelivery(run);
    $("workspace").scrollIntoView({ behavior: "smooth", block: "start" });
  }

  // ---------------------------------------------------------------------------
  // Live SSE Fine-Tuning Execution
  // ---------------------------------------------------------------------------
  async function launchFineTune(event) {
    event.preventDefault();
    if (state.isRunning) return;

    const prompt = $("prompt-input").value.trim();
    const budgetUsd = Number($("budget-number").value) || 20;
    if (prompt.length < 10) {
      alert("Please enter at least 10 characters describing your SLM use case.");
      return;
    }

    state.isRunning = true;
    state.trials = [];
    state.deployment = null;
    state.currentRun = null;

    $("btn-launch").disabled = true;
    $("btn-launch").textContent = "Agent Running on Verda...";
    $("workspace").classList.remove("hidden");
    $("panel-data").classList.add("hidden");
    $("panel-training").classList.add("hidden");
    $("panel-delivery").classList.add("hidden");
    $("endpoint-panel").classList.add("hidden");
    $("eval-diff-wrap").classList.add("hidden");
    $("winning-acc-badge").classList.add("hidden");

    setStep(1);
    setBanner("Analyzing use case and computing Exploration vs. Exploitation GPU budget plan...", true);
    $("workspace").scrollIntoView({ behavior: "smooth", block: "start" });

    const body = {
      prompt,
      budget_usd: budgetUsd,
      seed_data: $("seed-textarea").value.trim() || null,
      seed_data_format: "auto",
      size_preference: $("size-pref").value,
      execution_mode: "auto",
      location_code: $("location-select").value,
    };

    try {
      const response = await fetch("/api/v1/runs/stream", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });

      if (!response.ok || !response.body) {
        const errText = await response.text();
        throw new Error(errText || `HTTP ${response.status}`);
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder("utf-8");
      let buffer = "";

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });

        let splitIdx;
        while ((splitIdx = buffer.indexOf("\n\n")) !== -1) {
          const chunk = buffer.slice(0, splitIdx).trim();
          buffer = buffer.slice(splitIdx + 2);
          if (!chunk) continue;

          let eventName = "message";
          const dataLines = [];
          for (const line of chunk.split("\n")) {
            if (line.startsWith("event:")) eventName = line.slice(6).trim();
            else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
          }
          if (!dataLines.length) continue;

          const payload = JSON.parse(dataLines.join("\n"));
          handleSseEvent(eventName, payload);
        }
      }
    } catch (err) {
      setBanner(`Run failed: ${err.message}`, true);
    } finally {
      state.isRunning = false;
      $("btn-launch").disabled = false;
      $("btn-launch").textContent = "Launch Autonomous Fine-Tune →";
      loadHistory();
    }
  }

  function handleSseEvent(name, data) {
    if (name === "run_started") {
      state.currentRunId = data.run_id;
      setStep(1);
    } else if (name === "plan_ready") {
      renderBudget(data.budget, data.task_spec);
      setStep(2);
      setBanner("Curating & enriching domain training data via Keenable Search/Fetch + HF Hub...", true);
    } else if (name === "data_ready") {
      renderDataset(data.dataset, data.run_id);
      renderBudget(data.budget, null);
      setStep(3);
      setBanner("Launching Verda Spot GPU exploration pilots to benchmark candidate SLMs...", true);
    } else if (name === "trial_started") {
      setStep(3);
      setBanner(
        `Exploration Pilot #${data.trial_number}: fine-tuning ${data.model_id} on Verda ${data.gpu_type}...`,
        true
      );
    } else if (name === "trial_completed") {
      state.trials.push(data.trial);
      renderTrials(state.trials);
      renderBudget(data.budget, null);
      if (data.dataset) renderDataset(data.dataset, data.run_id);
    } else if (name === "final_run_started") {
      setStep(4);
      setBanner(
        `Final Exploitation Run: training ${data.model_id} on dedicated Verda ${data.gpu_type} (${fmtUsd(data.allocated_usd)} allocated)...`,
        true
      );
    } else if (name === "final_run_completed") {
      state.trials.push(data.trial);
      renderTrials(state.trials);
      renderBudget(data.budget, null);
      setStep(5);
      setBanner("Packaging downloadable LoRA SafeTensors weights & Verda deployment manifest...", true);
    } else if (name === "run_complete") {
      state.currentRun = data;
      setStep(6);
      setBanner("", false);
      renderBudget(data.budget, data.task_spec);
      renderDataset(data.dataset, data.run_id);
      renderTrials(data.trials || []);
      renderDelivery(data);
    } else if (name === "error") {
      setBanner(`Error: ${data.message}`, true);
    }
  }

  // ---------------------------------------------------------------------------
  // One-Click Deploy on Verda + Live Endpoint Playground
  // ---------------------------------------------------------------------------
  async function deployOnVerda() {
    if (!state.currentRunId) return;
    const btn = $("btn-deploy-verda");
    btn.disabled = true;
    btn.textContent = "Deploying on Verda...";
    try {
      const res = await fetch(`/api/v1/runs/${encodeURIComponent(state.currentRunId)}/deploy`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          min_replicas: $("chk-scale-zero").checked ? 0 : 1,
          max_replicas: 2,
          is_spot: $("chk-spot-serve").checked,
        }),
      });
      if (!res.ok) {
        const msg = await res.text();
        throw new Error(msg || `HTTP ${res.status}`);
      }
      const dep = await res.json();
      renderDeployment(dep);
      loadHistory();
      $("endpoint-panel").scrollIntoView({ behavior: "smooth", block: "nearest" });
    } catch (err) {
      alert(`Deployment failed: ${err.message}`);
    } finally {
      btn.disabled = false;
      btn.textContent = "Deploy on Verda →";
    }
  }

  async function testDeployedEndpoint() {
    if (!state.deployment) return;
    const input = $("playground-input").value.trim();
    if (!input) return;
    const out = $("playground-output");
    out.classList.remove("hidden");
    out.textContent = "Calling deployed Verda endpoint...";

    try {
      const res = await fetch(`/api/v1/deployments/${encodeURIComponent(state.deployment.deployment_id)}/v1/chat/completions`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${state.deployment.api_key}`,
        },
        body: JSON.stringify({
          model: state.deployment.model_name,
          messages: [{ role: "user", content: input }],
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      const content = data.choices?.[0]?.message?.content || JSON.stringify(data, null, 2);
      const lat = data.verda_metadata?.latency_ms ?? "—";
      out.textContent = `${content}\n\n— model: ${data.model} · latency: ${lat}ms · tokens: ${data.usage?.total_tokens ?? "—"}`;
    } catch (err) {
      out.textContent = `Request error: ${err.message}`;
    }
  }

  // ---------------------------------------------------------------------------
  // Event Wiring
  // ---------------------------------------------------------------------------
  document.querySelectorAll(".preset-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const p = PRESETS[btn.getAttribute("data-preset")];
      if (!p) return;
      $("prompt-input").value = p.prompt;
      $("budget-slider").value = String(p.budget);
      $("budget-number").value = String(p.budget);
      $("playground-input").value = p.testInput;
      schedulePreview();
    });
  });

  $("budget-slider").addEventListener("input", (e) => {
    $("budget-number").value = e.target.value;
    schedulePreview();
  });

  $("budget-number").addEventListener("input", (e) => {
    const val = Math.max(2, Math.min(500, Number(e.target.value) || 20));
    $("budget-slider").value = String(Math.min(200, val));
    schedulePreview();
  });

  document.querySelectorAll(".chip-mini[data-budget]").forEach((chip) => {
    chip.addEventListener("click", () => {
      document.querySelectorAll(".chip-mini[data-budget]").forEach((c) => c.classList.remove("active"));
      chip.classList.add("active");
      const v = chip.getAttribute("data-budget");
      $("budget-number").value = v;
      $("budget-slider").value = v;
      schedulePreview();
    });
  });

  $("prompt-input").addEventListener("input", schedulePreview);
  $("size-pref").addEventListener("change", schedulePreview);

  $("btn-toggle-seed").addEventListener("click", () => {
    $("seed-box").classList.toggle("hidden");
  });

  $("seed-textarea").addEventListener("input", () => {
    updateSeedRowCount();
    schedulePreview();
  });

  $("seed-file-input").addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    $("seed-textarea").value = await file.text();
    updateSeedRowCount();
    schedulePreview();
  });

  $("btn-load-sample-seed").addEventListener("click", () => {
    $("seed-textarea").value = SAMPLE_SEED_JSONL;
    updateSeedRowCount();
    schedulePreview();
  });

  $("btn-clear-seed").addEventListener("click", () => {
    $("seed-textarea").value = "";
    $("seed-file-input").value = "";
    updateSeedRowCount();
    schedulePreview();
  });

  $("run-form").addEventListener("submit", launchFineTune);
  $("btn-deploy-verda").addEventListener("click", deployOnVerda);
  $("btn-test-endpoint").addEventListener("click", testDeployedEndpoint);

  $("btn-reveal-key").addEventListener("click", () => {
    const inp = $("dep-apikey-input");
    const masked = inp.type === "password";
    inp.type = masked ? "text" : "password";
    $("btn-reveal-key").textContent = masked ? "Hide" : "Show";
  });

  $("btn-copy-endpoint").addEventListener("click", async () => {
    await navigator.clipboard.writeText($("dep-endpoint-input").value);
    $("btn-copy-endpoint").textContent = "Copied!";
    setTimeout(() => ($("btn-copy-endpoint").textContent = "Copy"), 1500);
  });

  $("btn-copy-key").addEventListener("click", async () => {
    await navigator.clipboard.writeText($("dep-apikey-input").value);
    $("btn-copy-key").textContent = "Copied!";
    setTimeout(() => ($("btn-copy-key").textContent = "Copy"), 1500);
  });

  document.querySelectorAll(".code-tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      document.querySelectorAll(".code-tab").forEach((t) => t.classList.remove("active"));
      tab.classList.add("active");
      state.activeCodeLang = tab.getAttribute("data-lang");
      if (state.deployment) {
        $("dep-code-block").textContent = buildCodeSnippet(state.deployment, state.activeCodeLang);
      }
    });
  });

  $("btn-open-history").addEventListener("click", () => {
    loadHistory();
    $("history-drawer").classList.remove("hidden");
  });
  $("btn-close-history").addEventListener("click", () => $("history-drawer").classList.add("hidden"));
  $("history-drawer").addEventListener("click", (e) => {
    if (e.target === $("history-drawer")) $("history-drawer").classList.add("hidden");
  });

  $("brand-home").addEventListener("click", () => {
    window.scrollTo({ top: 0, behavior: "smooth" });
  });

  // Init
  loadStatus();
  loadHistory();
  updatePlanPreview();
})();
