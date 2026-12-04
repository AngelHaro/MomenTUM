// header — fixed header, live marquee from GET /api/v1/status, iOS-style mobile menu.
export function init(root, core) {
  const $ = (s) => root.querySelector(s);
  const burger = $("#hdr-burger");
  const menu = $("#hdr-menu");
  const scrim = $("[data-menu-scrim]");
  const live = $("#hdr-live");
  const track = $("[data-live-track]");
  const resumeBtns = [$("#hdr-resume"), $("[data-menu-resume]")];
  const SRC = "header";
  const emit = (name, detail = {}) => core.emit(name, { ...detail, source: SRC });

  /* ---------- menu ---------- */
  let open = false;
  let closeTimer = 0;
  const rows = () => [...menu.querySelectorAll(".hdr__row:not([hidden])")];

  function setMenu(next, { restoreFocus = true } = {}) {
    if (next === open) return;
    open = next;
    clearTimeout(closeTimer);
    burger.setAttribute("aria-expanded", String(open));
    root.classList.toggle("is-menu-open", open);
    if (open) {
      menu.hidden = false;
      void menu.offsetWidth; // commit the closed state so the transition runs
      menu.classList.add("is-open");
      rows()[0]?.focus({ preventScroll: true });
    } else {
      menu.classList.remove("is-open");
      if (core.reduced) menu.hidden = true;
      else closeTimer = setTimeout(() => { if (!open) menu.hidden = true; }, 520);
      if (restoreFocus) burger.focus({ preventScroll: true });
    }
  }

  burger.addEventListener("click", () => setMenu(!open));
  scrim.addEventListener("click", () => setMenu(false));
  addEventListener("keydown", (e) => {
    if (!open) return;
    if (e.key === "Escape") { e.preventDefault(); setMenu(false); return; }
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const r = rows();
      const i = r.indexOf(document.activeElement);
      const n = e.key === "ArrowDown" ? (i + 1) % r.length : (i - 1 + r.length) % r.length;
      r[n].focus({ preventScroll: true });
    } else if (e.key === "Tab") {
      const r = [burger, ...rows()];
      const i = r.indexOf(document.activeElement);
      if (e.shiftKey && i <= 0) { e.preventDefault(); r[r.length - 1].focus(); }
      else if (!e.shiftKey && i === r.length - 1) { e.preventDefault(); r[0].focus(); }
    }
  });
  const mq = matchMedia("(min-width: 901px)");
  const onMq = () => { if (mq.matches) setMenu(false, { restoreFocus: false }); };
  mq.addEventListener ? mq.addEventListener("change", onMq) : mq.addListener(onMq);
  addEventListener("resize", onMq);

  /* ---------- navigation + actions ---------- */
  root.addEventListener("click", (e) => {
    const anchor = e.target.closest('a[href^="#"]');
    if (anchor && menu.contains(anchor)) setMenu(false); // native anchor scroll continues
  });
  const train = () => emit("intake:focus");
  const resume = () => emit("app:open", { resume: true });
  $("#hdr-cta").addEventListener("click", train);
  $("[data-menu-cta]").addEventListener("click", () => { setMenu(false); train(); });
  $("#hdr-resume").addEventListener("click", resume);
  $("[data-menu-resume]").addEventListener("click", () => { setMenu(false); resume(); });

  core.on("app:state", (d) => {
    const has = !!(d && d.hasSession);
    for (const b of resumeBtns) b.hidden = !has;
  });

  /* ---------- marquee ---------- */
  let stageOpen = false;
  let ready = false;
  const sync = () => live.classList.toggle("is-on", ready && stageOpen);
  core.on("stage:open", () => { stageOpen = true; sync(); });
  core.on("stage:close", () => { stageOpen = false; sync(); });

  const trimB = (n) => String(+n.toFixed(1));
  const num = (v) => typeof v === "number" && Number.isFinite(v);
  const item = (label, parts) => {
    const el = document.createElement("span");
    el.className = "hdr__it";
    const s = document.createElement("small");
    s.textContent = label;
    el.append(s);
    for (const [tag, text] of parts) {
      const n = document.createElement(tag);
      n.textContent = text;
      el.append(n);
    }
    return el;
  };

  function buildItems(st) {
    const out = [];
    for (const m of Array.isArray(st.slm_catalog) ? st.slm_catalog : []) {
      if (!m || !m.short_name || !num(m.params_b)) continue;
      out.push(item("Model", [["b", m.short_name], ["span", trimB(m.params_b) + "B"]]));
    }
    for (const g of Array.isArray(st.gpu_catalog) ? st.gpu_catalog : []) {
      if (!g || !g.code || !num(g.vram_gb) || !num(g.hourly_usd)) continue;
      out.push(item("GPU", [["b", g.code], ["span", `${g.vram_gb} GB · $${g.hourly_usd.toFixed(2)}/h on demand`]]));
    }
    if (st.active_llm_provider) {
      out.push(item("Agent", [["b", st.active_llm_provider === "verda" ? "Kimi K3.1 Pro on Verda" : String(st.active_llm_provider)]]));
    }
    if (st.creem_mode === "test") out.push(item("Payments", [["b", "CREEM test mode"]]));
    if (st.warm_gpu_worker && st.warm_gpu_worker.env_ready) {
      out.push(item("Warm GPU", [["b", `${st.warm_gpu_worker.gpu_code} ready`]]));
    }
    return out;
  }

  function mountMarquee(st) {
    const items = buildItems(st);
    if (!items.length) return;
    const loc = $("[data-live-loc]");
    if (st.verda_location_code) loc.textContent = st.verda_location_code;
    const flow = document.createElement("div");
    flow.className = "hdr__flow";
    const mkSet = (reps, hidden) => {
      const set = document.createElement("div");
      set.className = "hdr__set";
      if (hidden) set.setAttribute("aria-hidden", "true");
      for (let r = 0; r < reps; r++) for (const it of items) set.append(r || hidden ? it.cloneNode(true) : it);
      return set;
    };
    let reps = 1;
    const build = () => {
      flow.replaceChildren();
      const first = mkSet(reps, false);
      flow.append(first);
      if (!core.reduced) flow.append(mkSet(reps, true));
      return first;
    };
    let first = build();
    track.append(flow);
    live.hidden = false; // laid out (still opacity 0) so it can be measured

    const measure = () => {
      if (core.reduced) return;
      const baseW = first.getBoundingClientRect().width / reps;
      const viewW = track.clientWidth;
      if (baseW > 0 && baseW * reps < viewW) {
        reps = Math.ceil(viewW / baseW);
        first = build();
        return measure();
      }
      // translateX(-50%) = exactly one set width → 36 px/s
      flow.style.setProperty("--hdr-dur", Math.max(20, first.getBoundingClientRect().width / 36).toFixed(2) + "s");
    };
    measure();
    if ("ResizeObserver" in window && !core.reduced) new ResizeObserver(measure).observe(track);
    document.fonts?.ready?.then(measure);
    document.addEventListener("visibilitychange", () => flow.classList.toggle("is-paused", document.hidden));
    ready = true;
    sync();
  }

  (async () => {
    try {
      const ctl = new AbortController();
      const t = setTimeout(() => ctl.abort(), 8000);
      const res = await fetch("/api/v1/status", { signal: ctl.signal, headers: { Accept: "application/json" } });
      clearTimeout(t);
      if (!res.ok) return;
      const st = await res.json();
      if (st && typeof st === "object") mountMarquee(st);
    } catch (_) {
      /* API down: the marquee stays hidden */
    }
  })();
}
