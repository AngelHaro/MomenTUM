// MomenTUM atmos: fixed aurora background + hero orb (canvas 2D) module.
// Exports: init(root, core), create(canvas, core) -> { setState(name), destroy() }

/* ---------------------------------------------------------------- aurora */

function startAurora(canvas, core) {
  const phone = core.isPhone();
  const W = phone ? 160 : 240;
  const H = phone ? 100 : 150;
  canvas.width = W;
  canvas.height = H;
  const ctx = canvas.getContext("2d");
  const img = ctx.createImageData(W, H);
  const px = img.data;
  const tmp = new Uint8ClampedArray(W * H * 4);
  const sinCol = new Float32Array(W);
  const sinRow = new Float32Array(H);
  const y0 = Math.floor(H * 0.45);
  const R = 4;
  const ss = (a, b, x) => {
    const u = Math.min(1, Math.max(0, (x - a) / (b - a)));
    return u * u * (3 - 2 * u);
  };
  const rowA = new Float32Array(H);
  for (let y = 0; y < H; y++) rowA[y] = y < y0 ? 0 : ss(0.45, 1, y / H) * 0.55;

  // box blur (radius R, edge clamp). Horizontal: four running sums per row; vertical: column sums, row by row.
  const inv = 1 / (2 * R + 1);
  const csum = new Float32Array(W * 4);
  const rowBase = Math.max(0, y0 - 3 * R - 1); // rows above this stay empty
  function blurH(src, dst, ya) {
    for (let y = ya; y < H; y++) {
      const o = y * W * 4;
      let s0 = 0, s1 = 0, s2 = 0, s3 = 0;
      for (let k = -R; k <= R; k++) {
        const j = o + Math.min(W - 1, Math.max(0, k)) * 4;
        s0 += src[j]; s1 += src[j + 1]; s2 += src[j + 2]; s3 += src[j + 3];
      }
      for (let i = 0; i < W; i++) {
        const d = o + i * 4;
        dst[d] = s0 * inv; dst[d + 1] = s1 * inv; dst[d + 2] = s2 * inv; dst[d + 3] = s3 * inv;
        const ja = o + Math.min(W - 1, i + R + 1) * 4;
        const js = o + Math.max(0, i - R) * 4;
        s0 += src[ja] - src[js]; s1 += src[ja + 1] - src[js + 1]; s2 += src[ja + 2] - src[js + 2]; s3 += src[ja + 3] - src[js + 3];
      }
    }
  }
  function blurV(src, dst, ya) {
    const n = W * 4;
    csum.fill(0);
    for (let k = -R; k <= R; k++) {
      const o = Math.min(H - 1, Math.max(ya, ya + k)) * n;
      for (let c = 0; c < n; c++) csum[c] += src[o + c];
    }
    for (let y = ya; y < H; y++) {
      const o = y * n;
      const oa = Math.min(H - 1, y + R + 1) * n;
      const os = Math.max(ya, y - R) * n;
      for (let c = 0; c < n; c++) {
        dst[o + c] = csum[c] * inv;
        csum[c] += src[oa + c] - src[os + c];
      }
    }
  }

  function frame(t) {
    for (let x = 0; x < W; x++) sinCol[x] = Math.sin((x * 240 / W) * 0.018 - t * 0.27);
    for (let y = y0; y < H; y++) sinRow[y] = Math.sin((y * 150 / H) * 0.06 + t * 0.21);
    for (let y = y0; y < H; y++) {
      const a = rowA[y] * 255;
      const sr = 1.7 * sinRow[y];
      let i = y * W * 4;
      for (let x = 0; x < W; x++) {
        const f = 0.5 + 0.5 * Math.sin((x * 240 / W) * 0.045 + t * 0.35 + sr) * sinCol[x];
        const e = Math.max(0, f - 0.7) * 0.9;
        const r = 12 + 58 * f;
        const g = 18 + 102 * f;
        const b = 58 + 197 * f;
        px[i] = r + (130 - r) * e;
        px[i + 1] = g + (100 - g) * e;
        px[i + 2] = b + (255 - b) * e;
        px[i + 3] = a * f;
        i += 4;
      }
    }
    // a few rows above the aurora: transparent, colour copied so the blur does not darken the edge
    const base = y0 * W * 4;
    for (let y = rowBase; y < y0; y++) {
      px.copyWithin(y * W * 4, base, base + W * 4);
      for (let x = 0; x < W; x++) px[y * W * 4 + x * 4 + 3] = 0;
    }
    for (let pass = 0; pass < 3; pass++) {
      blurH(px, tmp, rowBase);
      blurV(tmp, px, rowBase);
    }
    ctx.putImageData(img, 0, 0);
  }

  let first = true;
  const draw = (t) => {
    frame(t);
    if (first) {
      first = false;
      canvas.classList.add("is-on");
    }
  };
  if (core.reduced) {
    draw(4);
    return { stop() {}, frame };
  }
  const gap = 1 / (phone ? 20 : 30) - 0.002;
  let acc = gap;
  const stop = core.raf((t, dt) => {
    acc += dt;
    if (acc < gap) return;
    acc = 0;
    draw(t);
  });
  return { stop, frame };
}

/* -------------------------------------------------------------- hero orb */

const TARGETS = {
  idle: { speed: 0.35, spread: 0, scale: 1 },
  search: { speed: 1.6, spread: 0, scale: 0.94 },
  answer: { speed: 0.5, spread: 1, scale: 1.08 },
};
const STATES = ["idle", "search", "answer", "rest"];
const TAU = Math.PI * 2;

// band colours: [soft wide, mid, bright core] as "r,g,b"
const BANDS = [
  { sign: 1, soft: "0,102,204", mid: "90,162,234", core: "190,222,252", ph: 0 },
  { sign: -1, soft: "70,70,230", mid: "120,130,250", core: "205,200,255", ph: 2.1 },
];

export function create(canvas, core) {
  const ctx = canvas.getContext("2d");
  const phone = core.isPhone() || matchMedia("(pointer: coarse)").matches;
  const touch = core.isTouch() || matchMedia("(pointer: coarse)").matches;
  const reduced = core.reduced;
  const N = phone ? 80 : 160;

  const px = new Float32Array(N + 1);
  const py = new Float32Array(N + 1);
  const pz = new Float32Array(N + 1);
  const qx = new Float32Array(N + 1);
  const qy = new Float32Array(N + 1);
  const qz = new Float32Array(N + 1);
  const M = new Float32Array(9);

  let cssW = 0;
  let cssH = 0;
  let dpr = 1;
  let cx = 0;
  let cy = 0;
  let R0 = 64;
  // DOM layer under the canvas: soft glow + dark sphere body (cheap for the compositor, no per-frame raster)
  const halo = document.createElement("div");
  halo.className = "orb-halo";
  halo.setAttribute("aria-hidden", "true");
  halo.innerHTML = '<i class="orb-halo__glow"></i><i class="orb-halo__body"></i>';
  const haloGlow = halo.firstChild;
  const haloBody = halo.lastChild;
  if (canvas.parentNode) canvas.parentNode.insertBefore(halo, canvas);

  let state = "idle";
  let speed = TARGETS.idle.speed;
  let spread = 0;
  let scale = 1;
  let rot = 0.6;
  let wt = 0;
  let clock = 0;
  let tx = 0;
  let ty = 0;
  let ptx = 0;
  let pty = 0;
  let restLeft = 0;

  function layout() {
    dpr = Math.min(2, window.devicePixelRatio || 1);
    cssW = canvas.clientWidth || window.innerWidth;
    cssH = canvas.clientHeight || window.innerHeight;
    canvas.width = Math.max(1, Math.round(cssW * dpr));
    canvas.height = Math.max(1, Math.round(cssH * dpr));
    cx = cssW / 2;
    const short = cssH < 620;
    cy = cssH * (short ? 0.3 : cssW <= 640 ? 0.32 : 0.34);
    R0 = short ? Math.max(48, Math.min(0.17 * Math.min(cssW, cssH), 0.15 * cssH)) : Math.max(64, 0.17 * Math.min(cssW, cssH));
    const gs = Math.round(R0 * 5);
    const bs = Math.round(R0 * 2);
    haloGlow.style.cssText = "width:" + gs + "px;height:" + gs + "px;margin:" + -gs / 2 + "px 0 0 " + -gs / 2 + "px";
    haloBody.style.cssText =
      "width:" + bs + "px;height:" + bs + "px;margin:" + -bs / 2 + "px 0 0 " + -bs / 2 + "px;box-shadow:inset 0 0 " + Math.round(R0 * 0.22) + "px rgba(140,185,255,.38)";
    halo.style.left = canvas.offsetLeft + cx + "px";
    halo.style.top = canvas.offsetTop + cy + "px";
  }

  // M = G * B (B: band tilt about z then x; G: spin about y, then pointer tilt, then a fixed view pitch)
  function matrix(tiltZ, tiltX) {
    const cz = Math.cos(tiltZ), sz = Math.sin(tiltZ);
    const cxx = Math.cos(tiltX), sxx = Math.sin(tiltX);
    // B = Rx(tiltX) * Rz(tiltZ)
    const b = [cz, -sz, 0, cxx * sz, cxx * cz, -sxx, sxx * sz, sxx * cz, cxx];
    const cr = Math.cos(rot + tx * 1.2), sr = Math.sin(rot + tx * 1.2);
    const pitch = 0.32 + ty * 1.2;
    const cp = Math.cos(pitch), sp = Math.sin(pitch);
    // G = Rx(pitch) * Ry(rot)
    const g = [cr, 0, sr, sp * sr, cp, -sp * cr, -cp * sr, sp, cp * cr];
    for (let i = 0; i < 3; i++) {
      for (let j = 0; j < 3; j++) {
        M[i * 3 + j] = g[i * 3] * b[j] + g[i * 3 + 1] * b[3 + j] + g[i * 3 + 2] * b[6 + j];
      }
    }
  }

  // sample one wavy ribbon centre line into (X, Y, Z) in screen space (y down), radius R
  function sample(X, Y, Z, off, phase, R) {
    for (let i = 0; i <= N; i++) {
      const a = (i / N) * TAU;
      const c = Math.cos(a);
      let y = off + 0.22 * Math.sin(2.6 * c + wt + phase);
      y = Math.max(-0.95, Math.min(0.95, y));
      const r = Math.sqrt(1 - y * y);
      const x0 = r * c;
      const z0 = r * Math.sin(a);
      X[i] = cx + (M[0] * x0 + M[1] * y + M[2] * z0) * R;
      Y[i] = cy - (M[3] * x0 + M[4] * y + M[5] * z0) * R;
      Z[i] = M[6] * x0 + M[7] * y + M[8] * z0;
    }
  }

  // path of the points with lo <= z < hi. Runs start at the previous point and end one point late, so bins overlap without gaps.
  function sidePath(X, Y, Z, lo, hi) {
    const p = new Path2D();
    let on = false;
    for (let i = 0; i <= N; i++) {
      const ok = Z[i] >= lo && Z[i] < hi;
      if (ok) {
        if (!on) {
          p.moveTo(X[i > 0 ? i - 1 : i], Y[i > 0 ? i - 1 : i]);
          on = true;
        }
        p.lineTo(X[i], Y[i]);
      } else if (on) {
        p.lineTo(X[i], Y[i]);
        on = false;
      }
    }
    return p;
  }

  function draw() {
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.globalCompositeOperation = "source-over";
    const R = R0 * scale;
    const cb = R0 * 1.3 + 4; // everything is drawn inside this box
    ctx.clearRect(cx - cb, cy - cb, cb * 2, cb * 2);
    const lang = clock * 0.35 + 0.8; // rotating light direction
    const lx = Math.cos(lang);
    const ly = Math.sin(lang) * 0.7 - 0.25;
    halo.style.transform = "translate(0,0) scale(" + scale.toFixed(4) + ")";

    // bands: sample once
    const bands = [];
    for (const b of BANDS) {
      const off = b.sign * spread * 0.42;
      const tz = b.sign * (b.sign > 0 ? 0.75 : 0.5) * (1 - 0.65 * spread);
      matrix(tz, (b.sign > 0 ? 0.35 : -0.75) * (1 - 0.5 * spread));
      sample(px, py, pz, off, b.ph, R);
      const back = sidePath(px, py, pz, -2, 0);
      const front = sidePath(px, py, pz, 0, 2);
      sample(qx, qy, qz, off - 0.04, b.ph, R);
      const core = sidePath(qx, qy, qz, 0, 2);
      bands.push({ b, back, front, core });
    }

    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    // back faces at ~35 percent
    ctx.save();
    ctx.beginPath();
    ctx.arc(cx, cy, R, 0, TAU);
    ctx.clip();
    ctx.globalCompositeOperation = "lighter";
    for (const { b, back } of bands) {
      ctx.strokeStyle = "rgba(" + b.soft + ",0.35)";
      ctx.lineWidth = R * 0.12;
      ctx.stroke(back);
      ctx.strokeStyle = "rgba(" + b.mid + ",0.35)";
      ctx.lineWidth = R * 0.03;
      ctx.stroke(back);
    }
    ctx.restore();
    ctx.globalCompositeOperation = "source-over";

    // Fresnel rim: lit arc on the light side (the all-round inner falloff is a CSS inset shadow on the body)
    const g = ctx.createLinearGradient(cx + lx * R, cy + ly * R, cx - lx * R, cy - ly * R);
    g.addColorStop(0, "rgba(200,228,255,0.95)");
    g.addColorStop(0.5, "rgba(130,170,240,0.25)");
    g.addColorStop(1, "rgba(100,130,230,0.08)");
    ctx.strokeStyle = g;
    ctx.lineWidth = Math.max(1.2, R * 0.016);
    ctx.beginPath();
    ctx.arc(cx, cy, R, 0, TAU);
    ctx.stroke();

    // front ribbons, additive; stroked with a radial gradient whose alpha falls off toward the limb so they melt into the edge
    const fade = (rgb, a) => {
      const f = ctx.createRadialGradient(cx, cy, 0, cx, cy, R);
      f.addColorStop(0, "rgba(" + rgb + "," + a + ")");
      f.addColorStop(0.62, "rgba(" + rgb + "," + a + ")");
      f.addColorStop(0.93, "rgba(" + rgb + "," + a * 0.3 + ")");
      f.addColorStop(1, "rgba(" + rgb + "," + a * 0.05 + ")");
      return f;
    };
    ctx.globalCompositeOperation = "lighter";
    for (const { b, front, core } of bands) {
      ctx.strokeStyle = fade(b.soft, 0.4);
      ctx.lineWidth = R * 0.15;
      ctx.stroke(front);
      ctx.strokeStyle = fade(b.mid, 0.8);
      ctx.lineWidth = R * 0.04;
      ctx.stroke(front);
      ctx.strokeStyle = fade(b.core, 0.95);
      ctx.lineWidth = Math.max(1.2, R * 0.014);
      ctx.stroke(core);
    }
    ctx.globalCompositeOperation = "source-over";
  }

  function step(dt) {
    const k = Math.min(1, 3 * dt);
    const T = TARGETS[state === "rest" ? lastActive : state];
    speed += (T.speed - speed) * k;
    spread += (T.spread - spread) * k;
    scale += (T.scale - scale) * k;
    rot += speed * dt;
    wt += dt * (0.5 + speed * 0.6);
    clock += dt;
    if (!touch) {
      const e = 1 - Math.pow(1 - 0.04, dt * 60);
      tx += (ptx - tx) * e;
      ty += (pty - ty) * e;
    }
    if (state === "rest" && !reduced) {
      restLeft -= dt;
      if (restLeft <= 0) stopLoop();
    }
  }

  // ---- loop control
  let lastActive = "idle";
  let stopRaf = null;
  let visible = false;
  let halted = false;
  let acc = 0;
  const gap = phone ? 1 / 30 - 0.002 : 0;

  function startLoop() {
    if (stopRaf || !visible || halted || reduced) return;
    acc = gap;
    stopRaf = core.raf((_, dt) => {
      acc += dt;
      if (acc < gap) return;
      step(acc);
      acc = 0;
      draw();
    });
  }
  function stopLoop() {
    if (stopRaf) {
      stopRaf();
      stopRaf = null;
    }
    halted = state === "rest";
  }

  function snap() {
    const T = TARGETS[state === "rest" ? lastActive : state];
    speed = T.speed;
    spread = T.spread;
    scale = T.scale;
    rot = 0.6;
    wt = 1.2;
    clock = 1.5;
  }

  function setState(name) {
    if (!STATES.includes(name)) return;
    state = name;
    halted = false;
    if (name !== "rest") lastActive = name;
    else restLeft = 1.5;
    if (reduced) {
      snap();
      draw();
      return;
    }
    startLoop();
  }

  // ---- listeners
  const onMove = (e) => {
    ptx = e.clientX / window.innerWidth - 0.5;
    pty = e.clientY / window.innerHeight - 0.5;
  };
  if (!touch && !reduced) window.addEventListener("pointermove", onMove, { passive: true });
  const ro = new ResizeObserver(() => {
    layout();
    if (reduced) snap();
    if (reduced || !stopRaf) draw();
  });
  ro.observe(canvas);
  layout();

  let stopVis = null;
  if (reduced) {
    snap();
    draw();
  } else {
    draw();
    stopVis = core.whileVisible(
      canvas,
      () => {
        visible = true;
        startLoop();
      },
      () => {
        visible = false;
        if (stopRaf) {
          stopRaf();
          stopRaf = null;
        }
      },
    );
  }

  return {
    setState,
    destroy() {
      window.removeEventListener("pointermove", onMove);
      halo.remove();
      ro.disconnect();
      if (stopVis) stopVis();
      if (stopRaf) stopRaf();
      stopRaf = null;
      visible = false;
    },
  };
}

/* ---------------------------------------------------------------- section */

export function init(root, core) {
  const canvas = root.querySelector(".atmos__waves");
  if (!canvas) return;
  const a = startAurora(canvas, core);
  return { destroy: a.stop, _frame: a.frame };
}
