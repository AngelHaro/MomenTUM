// stage: hero, real use-case bar (#task), morph s0..s4 into the glass panel that hosts the step flow (#flow).
// Owns only: morph, open/close, stage:state / stage:open / stage:close. The sliding between steps belongs to app.js.
export function init(root, core) {
  const $ = (s) => root.querySelector(s);
  const task = $("#task");
  const form = $("#hero-form");
  const send = $("#hero-send");
  const morph = $("#morph");
  const query = $(".morph__query");
  const panel = $(".morph__panel");
  const flow = $("#flow");
  const closeBtn = $("#app-close");
  if (!task || !morph || !panel || !flow) return;

  let st = 0; // 0..4 (4 = panel open)
  let timers = [];
  const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
  const later = (fn, ms) => timers.push(setTimeout(fn, ms));
  const clearTimers = () => {
    timers.forEach(clearTimeout);
    timers = [];
  };
  const emitState = (state) => core.emit("stage:state", { state });
  const setS = (n) => {
    st = n;
    for (let i = 0; i <= 4; i++) root.classList.toggle("s" + i, i === n);
  };
  const isOpen = () => st === 4;
  const queryText = () => task.value.trim().replace(/\s+/g, " ") || "Show me how it works";
  const toTop = () => {
    if (scrollY > 0) scrollTo({ top: 0, behavior: core.reduced ? "instant" : "smooth" });
  };

  /* ---------- input ---------- */
  const sync = () => morph.classList.toggle("has-text", task.value.trim().length > 0);
  const grow = () => {
    task.style.height = "auto";
    const h = clamp(task.scrollHeight, 24, 72);
    task.style.height = h + "px";
    root.style.setProperty("--bar-h", Math.max(56, h + 32) + "px");
  };
  task.addEventListener("input", () => {
    grow();
    sync();
    core.emit("task:change", { value: task.value, source: "hero" });
  });
  task.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      submit();
    }
  });
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    submit();
  });
  core.on("task:change", ({ value, source } = {}) => {
    if (source === "hero") return;
    task.value = value ?? "";
    grow();
    sync();
  });

  /* ---------- morph state machine ---------- */
  function submit() {
    if (st !== 0) return;
    query.textContent = queryText();
    task.blur();
    if (core.reduced) return enter("submit", true);
    clearTimers();
    form.inert = true;
    send.disabled = true;
    setS(1);
    later(() => {
      setS(2);
      emitState("search");
    }, 900);
    later(() => {
      setS(3);
      emitState("answer");
    }, 2100);
    later(() => {
      setS(4);
      panel.inert = false;
      core.emit("stage:open", { via: "submit" });
      later(() => emitState("rest"), 1500);
    }, 3100);
  }

  // jump to s4: from the bar directly (spring open) or instantly (reduced motion, page already scrolled)
  function enter(via, instant) {
    if (st === 4) return;
    clearTimers();
    query.textContent = queryText();
    if (instant) root.classList.add("is-instant");
    form.inert = true;
    send.disabled = true;
    setS(4);
    panel.inert = false;
    emitState("answer");
    later(() => emitState("rest"), instant ? 0 : 1500);
    core.emit("stage:open", { via });
    if (instant) requestAnimationFrame(() => requestAnimationFrame(() => root.classList.remove("is-instant")));
  }

  function close() {
    if (st !== 4) return;
    clearTimers();
    setS(0);
    panel.inert = true;
    form.inert = false;
    send.disabled = false;
    core.emit("stage:close", {});
    emitState("idle");
    if (!core.isTouch()) task.focus({ preventScroll: true });
  }

  // intake:focus / app:open: show the panel (instantly if the page is scrolled or motion is reduced), then go to the top
  function openPanel(via) {
    if (st === 0) enter(via, core.reduced || scrollY > 2);
    toTop();
  }
  core.on("intake:focus", () => openPanel("focus"));
  core.on("app:open", () => openPanel("resume"));

  closeBtn?.addEventListener("click", close);
  root.addEventListener("keydown", (e) => {
    if (e.key !== "Escape" || e.defaultPrevented || e.isComposing || st !== 4) return;
    if (!panel.contains(e.target) || flow.getAttribute("aria-busy") === "true") return;
    e.preventDefault();
    close();
  });

  /* ---------- boot ---------- */
  panel.inert = true;
  grow();
  sync();
  emitState("idle");
}
