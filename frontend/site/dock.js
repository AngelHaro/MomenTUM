// dock: floating bottom-right buddy (canvas 2D glass orb + ring) and nudge bubble driven by the real app:state phase.
const BLUE = "0,113,227";      // #0071e3 orb core + glow
const LIGHT = "156,200,244";   // #9cc8f4 highlight
const RING = "90,162,234";     // #5aa2ea thin ring
const OK = "108,197,155";      // #6cc59b training progress arc
const W = 80, H = 96, CX = 40, CY = 58, R_DOT = 12, R_RING = 22;
const TAU = Math.PI * 2;
const STORE = "momentum.nudge.phase";

const TEXT = {
  none: () => "Three questions, three priced plans. Want to start?",
  brief: () => "Reading your task…",
  examples: () => "Your sample outputs are ready to review.",
  plans: () => "Your three plans are ready.",
  checkout: () => "Checkout is open. Pay to start training.",
  training: (s) => `Training: ${Math.round(s.pct || 0)}%`,
  done: () => "Your model is ready.",
  failed: () => "Training stopped. Open to see why.",
};

const clamp = (v, a = 0, b = 1) => Math.min(b, Math.max(a, v));
const outBack = (p, s = 2.1) => 1 + (s + 1) * Math.pow(p - 1, 3) + s * Math.pow(p - 1, 2);
const inOut = (p) => (p < 0.5 ? 2 * p * p : 1 - Math.pow(-2 * p + 2, 2) / 2);

export function init(root, core) {
  const nudge = root.querySelector("#dock-nudge");
  const msg = root.querySelector("#dock-msg");
  const xBtn = root.querySelector("#dock-x");
  const buddy = root.querySelector("#dock-buddy");
  const canvas = buddy.querySelector("canvas");
  const ctx = canvas.getContext("2d");
  const reduced = () => core.reduced;

  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  canvas.width = Math.round(W * dpr);
  canvas.height = Math.round(H * dpr);

  // ---------- state ----------
  let stageVis = true; // #stage intersects the viewport (true until the observer says otherwise)
  let ctaVis = false;
  let footVis = false;
  let shown = false; // dock currently not away
  let app = null; // latest app:state (null until L has reported)
  let dismissedPhase = null;
  try { dismissedPhase = sessionStorage.getItem(STORE); } catch (_) {}
  let nudgeTimer = 0;
  let nudgeUp = false;

  // ---------- canvas animation ----------
  // anim.mode: 'gone' | 'enter' | 'idle' | 'exit'
  const anim = { mode: "gone", t0: 0, nextHop: 0, hopT0: -1, shownPct: 0, exitFrom: null };
  let stopLoop = null;
  let inView = true;
  let lastDraw = 0;

  const phase = () => (app ? app.phase : "none");
  const training = () => phase() === "training";
  const targetPct = () => clamp((app && app.pct) || 0, 0, 100);

  function ringArc(r, from, to, style, width, dash) {
    ctx.beginPath();
    ctx.arc(CX, CY, r, from, to);
    ctx.strokeStyle = style;
    ctx.lineWidth = width;
    ctx.lineCap = "round";
    ctx.setLineDash(dash || []);
    ctx.stroke();
    ctx.setLineDash([]);
  }

  function paint(p) {
    // p: {dy, sx, sy, ring (0..1 arc), ringScale, ringAlpha, glow, sweep (0..1|-1), pct (0..100|-1)}
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);
    if (p.glow > 0) {
      const g = ctx.createRadialGradient(CX, CY, 0, CX, CY, 34);
      g.addColorStop(0, `rgba(${BLUE},${0.35 * p.glow})`);
      g.addColorStop(1, `rgba(${BLUE},0)`);
      ctx.fillStyle = g;
      ctx.beginPath();
      ctx.arc(CX, CY, 34, 0, TAU);
      ctx.fill();
    }
    // ring
    if (p.ringAlpha > 0 && p.ring > 0) {
      ctx.save();
      ctx.translate(CX, CY);
      ctx.scale(p.ringScale, p.ringScale);
      ctx.translate(-CX, -CY);
      if (p.pct >= 0) {
        ringArc(R_RING, 0, TAU, `rgba(${OK},${0.2 * p.ringAlpha})`, 2.5);
        if (p.pct > 0.2) ringArc(R_RING, -Math.PI / 2, -Math.PI / 2 + TAU * (p.pct / 100), `rgba(${OK},${p.ringAlpha})`, 2.5);
      } else {
        ringArc(R_RING, -Math.PI / 2, -Math.PI / 2 + TAU * p.ring, `rgba(${RING},${0.75 * p.ringAlpha})`, 2.5);
        if (p.sweep >= 0) {
          const a = Math.sin(Math.PI * p.sweep);
          ctx.save();
          ctx.lineDashOffset = -p.sweep * 90;
          ringArc(R_RING, -Math.PI / 2, -Math.PI / 2 + TAU, `rgba(${LIGHT},${0.9 * a * p.ringAlpha})`, 2.5, [9, 9]);
          ctx.restore();
        }
      }
      ctx.restore();
    }
    // dot (squash anchored to its bottom)
    if (p.dotAlpha !== 0) {
      ctx.save();
      ctx.globalAlpha = p.dotAlpha === undefined ? 1 : p.dotAlpha;
      ctx.translate(CX, CY + R_DOT + p.dy);
      ctx.scale(p.sx, p.sy);
      ctx.beginPath();
      ctx.arc(0, -R_DOT, R_DOT, 0, TAU);
      ctx.fillStyle = `rgb(${BLUE})`;
      ctx.fill();
      ctx.beginPath();
      ctx.arc(0, -R_DOT, R_DOT - 1, Math.PI * 1.05, Math.PI * 1.55);
      ctx.strokeStyle = `rgba(${LIGHT},.95)`;
      ctx.lineWidth = 2;
      ctx.lineCap = "round";
      ctx.stroke();
      ctx.restore();
    }
  }

  const base = () => ({ dy: 0, sx: 1, sy: 1, ring: 1, ringScale: 1, ringAlpha: 1, glow: 1, sweep: -1, pct: -1, dotAlpha: 1 });

  function frame(now) {
    const s = (now - anim.t0) / 1000;
    const p = base();
    const isTrain = training();
    if (isTrain) {
      anim.shownPct += (targetPct() - anim.shownPct) * 0.08;
      if (Math.abs(targetPct() - anim.shownPct) < 0.05) anim.shownPct = targetPct();
      p.pct = anim.shownPct;
    } else anim.shownPct = 0;

    if (anim.mode === "enter") {
      const D = 66;
      p.dy = D * (1 - outBack(clamp(s / 0.65)));
      const u = clamp((s - 0.5) / 0.5);
      if (s >= 0.5 && u < 1) {
        const f = Math.exp(-5 * u) * Math.cos(7 * u);
        p.sx = 1 + 0.18 * f;
        p.sy = 1 - 0.16 * f;
      }
      p.ring = clamp((s - 0.75) / 0.55);
      p.ring = inOut(p.ring);
      p.ringAlpha = p.ring > 0 ? 1 : 0;
      if (s > 1.3 && s < 1.6) p.ringScale = 1 + 0.12 * Math.sin(Math.PI * ((s - 1.3) / 0.3));
      p.glow = clamp((s - 0.4) / 0.6);
      if (isTrain && p.ring < 1) p.pct = -1;
      if (s >= 1.6) {
        anim.mode = "idle";
        anim.t0 = now;
        anim.nextHop = now + 9000 + Math.random() * 6000;
      }
    } else if (anim.mode === "idle") {
      const b = 0.5 + 0.5 * Math.sin((s / 2.6) * TAU);
      if (!isTrain) p.ringScale = 1 + 0.045 * b;
      p.ringAlpha = 0.85 + 0.15 * b;
      p.glow = 0.75 + 0.25 * b;
      if (now >= anim.nextHop && anim.hopT0 < 0) anim.hopT0 = now;
      if (anim.hopT0 >= 0) {
        const hs = (now - anim.hopT0) / 1000;
        if (hs < 0.4) p.dy = -4 * Math.sin(Math.PI * (hs / 0.4));
        if (hs < 0.9 && !isTrain) p.sweep = hs / 0.9;
        if (hs >= 0.9) {
          anim.hopT0 = -1;
          anim.nextHop = now + 9000 + Math.random() * 6000;
        }
      }
    } else if (anim.mode === "exit") {
      const e = anim.exitFrom;
      if (s < 0.12) {
        const u = s / 0.12;
        p.sy = 1 - 0.15 * u;
        p.sx = 1 + 0.08 * u;
      } else {
        const u = clamp((s - 0.12) / 0.35);
        p.sy = 0.85;
        p.sx = 1.08;
        p.dy = 70 * u * u;
        p.ringAlpha = 1 - clamp(u * 2);
        p.glow = 1 - clamp(u * 2);
        if (s >= 0.47) {
          anim.mode = "gone";
          stopAnim();
          ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
          ctx.clearRect(0, 0, W, H);
          return;
        }
      }
      if (e && isTrain) p.pct = e;
    }
    paint(p);
  }

  function staticFrame() {
    const p = base();
    if (training()) p.pct = targetPct();
    paint(p);
  }

  function startAnim() {
    if (stopLoop || reduced()) return;
    stopLoop = core.raf(() => {
      const now = performance.now();
      if (!inView) return;
      if (core.isPhone() && now - lastDraw < 32) return; // <= 30fps on phones
      lastDraw = now;
      frame(now);
    });
  }
  function stopAnim() {
    if (stopLoop) stopLoop();
    stopLoop = null;
  }
  core.whileVisible(buddy, () => { inView = true; }, () => { inView = false; });
  // whileVisible only reports intersections; the away state is handled by stopAnim().

  function playEnter() {
    if (reduced()) { staticFrame(); return; }
    anim.mode = "enter";
    anim.t0 = performance.now();
    anim.hopT0 = -1;
    anim.shownPct = training() ? targetPct() : 0;
    startAnim();
  }
  function playExit() {
    if (reduced()) { stopAnim(); return; }
    if (anim.mode === "gone") return;
    anim.exitFrom = training() ? anim.shownPct : 0;
    anim.mode = "exit";
    anim.t0 = performance.now();
    startAnim();
  }

  // ---------- nudge ----------
  function setNudgeText() {
    const fn = TEXT[phase()] || TEXT.none;
    const txt = fn(app || {});
    if (msg.textContent !== txt) msg.textContent = txt;
    nudge.setAttribute("aria-live", training() ? "off" : "polite");
  }
  function showNudge(repop) {
    setNudgeText();
    nudge.classList.remove("is-out");
    if (!nudgeUp || nudge.hidden) {
      nudge.hidden = false;
      nudgeUp = true;
      repop = true;
    }
    if (repop && !reduced()) {
      nudge.classList.remove("is-in");
      void nudge.offsetWidth;
      nudge.classList.add("is-in");
    }
  }
  function hideNudge() {
    clearTimeout(nudgeTimer);
    nudgeTimer = 0;
    nudgeUp = false;
    nudge.hidden = true;
    nudge.classList.remove("is-in", "is-out");
  }
  // On phones the generic invitation would cover the content; only speak when there is a session to report on.
  const nudgeAllowed = () => shown && app && dismissedPhase !== phase() && !(core.isPhone() && phase() === "none");
  function scheduleNudge(delay) {
    clearTimeout(nudgeTimer);
    nudgeTimer = 0;
    if (!nudgeAllowed()) { hideNudge(); return; }
    if (nudgeUp) { showNudge(false); return; }
    nudgeTimer = setTimeout(() => { nudgeTimer = 0; if (nudgeAllowed()) showNudge(true); }, reduced() ? 0 : delay);
  }

  // ---------- visibility ----------
  function wanted() {
    return !stageVis && !ctaVis && !footVis;
  }
  function apply() {
    const want = wanted();
    if (want === shown) return;
    shown = want;
    root.classList.toggle("is-away", !shown);
    if (shown) {
      playEnter();
      scheduleNudge(1200 + (reduced() ? 0 : 400)); // buddy lands (~1.6s) 
    } else {
      hideNudge();
      playExit();
    }
  }

  // ---------- inputs ----------
  function observe() {
    const io = new IntersectionObserver((entries) => {
      for (const e of entries) {
        if (e.target.id === "stage") stageVis = e.isIntersecting;
        else if (e.target.id === "start-cta") ctaVis = e.isIntersecting;
        else if (e.target.id === "site-footer") footVis = e.isIntersecting;
      }
      apply();
    }, { rootMargin: "0px 0px 120px 0px" });
    let found = 0;
    for (const id of ["stage", "start-cta", "site-footer"]) {
      const el = document.getElementById(id);
      if (el) { io.observe(el); found++; }
    }
    return found;
  }
  if (observe() < 3) addEventListener("load", observe, { once: true });

  core.on("app:state", (d) => {
    if (!d) return;
    const prev = app ? app.phase : null;
    app = d;
    if (training() && anim.mode !== "gone" && prev !== "training") anim.shownPct = 0;
    if (reduced() && shown) staticFrame();
    const was = shown;
    apply();
    if (!shown || (!was && shown)) return;
    if (d.phase !== prev) {
      // phase changed: dismissal no longer applies
      if (dismissedPhase !== d.phase) scheduleNudge(prev === null ? 1200 : 0);
      else hideNudge();
    } else if (nudgeUp) setNudgeText();
    else scheduleNudge(1200);
  });

  xBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    dismissedPhase = phase();
    try { sessionStorage.setItem(STORE, dismissedPhase); } catch (_) {}
    hideNudge();
    buddy.focus({ preventScroll: true });
  });
  const open = () => core.emit("app:open", { resume: true });
  buddy.addEventListener("click", open);
  msg.addEventListener("click", open);

  if (reduced()) staticFrame();
}
