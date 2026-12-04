// MomenTUM site — shared helpers. Lead-owned. Passed to every section as init(root, core).
const mq = matchMedia("(prefers-reduced-motion: reduce)");

export const core = {
  get reduced() {
    return mq.matches;
  },
  bus: new EventTarget(),
  emit(name, detail) {
    core.bus.dispatchEvent(new CustomEvent(name, { detail }));
  },
  on(name, fn) {
    const h = (e) => fn(e.detail, e);
    core.bus.addEventListener(name, h);
    return () => core.bus.removeEventListener(name, h);
  },
  isPhone() {
    return innerWidth < 640;
  },
  isTouch() {
    return matchMedia("(hover: none) and (pointer: coarse)").matches;
  },

  onVisible(el, cb, { threshold = 0.25, once = true, rootMargin = "0px" } = {}) {
    if (!("IntersectionObserver" in window)) {
      cb(null);
      return () => {};
    }
    const io = new IntersectionObserver(
      (entries) => {
        for (const e of entries) {
          if (!e.isIntersecting) continue;
          cb(e);
          if (once) io.disconnect();
        }
      },
      { threshold, rootMargin },
    );
    io.observe(el);
    return () => io.disconnect();
  },

  whileVisible(el, start, stop) {
    if (!("IntersectionObserver" in window)) {
      start();
      return () => stop();
    }
    let on = false;
    const io = new IntersectionObserver((entries) => {
      const vis = entries.some((e) => e.isIntersecting);
      if (vis && !on) {
        on = true;
        start();
      } else if (!vis && on) {
        on = false;
        stop();
      }
    });
    io.observe(el);
    return () => {
      io.disconnect();
      if (on) stop();
    };
  },

  // rAF loop that pauses while the tab is hidden. fn(tSeconds, dtSeconds). Returns stop().
  raf(fn) {
    let id = 0;
    let last = 0;
    let alive = true;
    const tick = (now) => {
      if (!alive) return;
      const dt = last ? Math.min(0.05, (now - last) / 1000) : 0;
      last = now;
      fn(now / 1000, dt);
      id = requestAnimationFrame(tick);
    };
    const vis = () => {
      cancelAnimationFrame(id);
      last = 0;
      if (alive && !document.hidden) id = requestAnimationFrame(tick);
    };
    document.addEventListener("visibilitychange", vis);
    id = requestAnimationFrame(tick);
    return () => {
      alive = false;
      cancelAnimationFrame(id);
      document.removeEventListener("visibilitychange", vis);
    };
  },

  countUp(el, to, { duration = 1400, prefix = "", suffix = "", decimals = 0 } = {}) {
    const fmt = (v) => prefix + v.toFixed(decimals) + suffix;
    if (core.reduced) {
      el.textContent = fmt(to);
      return;
    }
    const t0 = performance.now();
    const step = (now) => {
      const u = Math.min(1, (now - t0) / duration);
      el.textContent = fmt(to * (1 - (1 - u) ** 3));
      if (u < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  },

  typeText(el, text, { cps = 36 } = {}) {
    if (core.reduced) {
      el.textContent = text;
      return Promise.resolve();
    }
    return new Promise((res) => {
      let n = 0;
      el.textContent = "";
      const id = setInterval(() => {
        n += 1;
        el.textContent = text.slice(0, n);
        if (n >= text.length) {
          clearInterval(id);
          res();
        }
      }, 1000 / cps);
    });
  },

  wait(ms) {
    return new Promise((r) => setTimeout(r, core.reduced ? 0 : ms));
  },
};

// Chat-turn reveal: idle → asked → typing (+140ms) → done (+380ms). Fires once per turn.
export function initTurns(scope = document) {
  const turns = [...scope.querySelectorAll(".turn")];
  for (const turn of turns) {
    const body = turn.querySelector(".turn-body");
    if (body) {
      if (!body.querySelector(".typing")) {
        const t = document.createElement("div");
        t.className = "typing";
        t.setAttribute("aria-hidden", "true");
        t.innerHTML = "<i></i><i></i><i></i>";
        body.prepend(t);
      }
      [...body.children].filter((c) => !c.classList.contains("typing")).forEach((c, i) => c.style.setProperty("--ti", Math.min(i, 4)));
    }
    const finish = () => {
      turn.dataset.state = "done";
      core.emit("turn:done", { id: turn.id, el: turn });
      turn.dispatchEvent(new CustomEvent("turn:done", { bubbles: true }));
      setTimeout(() => turn.classList.add("settled"), 1600);
    };
    if (core.reduced) {
      finish();
      continue;
    }
    turn.dataset.state = "idle";
    core.onVisible(
      turn,
      () => {
        turn.dataset.state = "asked";
        setTimeout(() => (turn.dataset.state = "typing"), 140);
        setTimeout(finish, 520);
      },
      { threshold: 0, rootMargin: "0px 0px -6% 0px" },
    );
  }
}

export function initReveals(scope = document) {
  for (const el of scope.querySelectorAll(".reveal")) {
    if (core.reduced) {
      el.classList.add("in");
      continue;
    }
    core.onVisible(el, () => el.classList.add("in"), { threshold: 0.12 });
  }
}

// Kept as a no-op so older call sites do not break: the press glow was removed on request.
export function initGlass() {}

// Rolling ticker pills: every 3.4s roll one line up and morph the window width to the new item.
export function initTickers(scope = document) {
  for (const tk of scope.querySelectorAll("[data-ticker]")) {
    const win = tk.querySelector(".tk-win");
    const roll = tk.querySelector(".tk-roll");
    if (!win || !roll || roll.children.length === 0 || tk.dataset.tickerOn) continue;
    tk.dataset.tickerOn = "1";
    const items = [...roll.children];
    const fit = (i) => (win.style.width = items[i].getBoundingClientRect().width + "px");
    if (core.reduced || items.length < 2) {
      requestAnimationFrame(() => fit(0));
      continue;
    }
    roll.append(items[0].cloneNode(true));
    let i = 0;
    requestAnimationFrame(() => fit(0));
    setInterval(() => {
      if (document.hidden || !tk.isConnected || tk.offsetParent === null) return;
      i += 1;
      roll.style.transform = `translateY(${-34 * i}px)`;
      fit(i % items.length);
      if (i === items.length) {
        setTimeout(() => {
          roll.classList.add("is-snap");
          roll.style.transform = "translateY(0)";
          i = 0;
          requestAnimationFrame(() => requestAnimationFrame(() => roll.classList.remove("is-snap")));
        }, 1150);
      }
    }, 3400);
  }
}

// Neutral assistant glyph for chat avatars (a four-point spark; not a logo).
export const AVATAR_SVG =
  '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2.5c.6 4.9 2.6 6.9 7.5 7.5v4c-4.9.6-6.900 2.600-7.500 7.500h-0c-.6-4.900-2.600-6.900-7.500-7.500v-4c4.900-.6 6.900-2.600 7.500-7.500z" transform="translate(0 -1.500)" fill="#fff"/></svg>';

// Forms never rely on native submission (sandboxed embeds block it): buttons marked
// data-submit="<form id>" and Enter in single-line fields fire a synthetic submit event instead.
export function initForms() {
  const fire = (form) => form && form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
  document.addEventListener("click", (ev) => {
    const btn = ev.target.closest?.("button[data-submit]");
    if (!btn || btn.disabled) return;
    fire(document.getElementById(btn.dataset.submit));
  });
  document.addEventListener("keydown", (ev) => {
    if (ev.key !== "Enter" || ev.isComposing || ev.defaultPrevented) return;
    const el = ev.target;
    if (!(el instanceof HTMLInputElement) || ["checkbox", "radio", "range", "file", "button"].includes(el.type)) return;
    const form = el.form;
    if (!form || !document.querySelector(`button[data-submit="${form.id}"]`)) return;
    ev.preventDefault();
    fire(form);
  });
}
