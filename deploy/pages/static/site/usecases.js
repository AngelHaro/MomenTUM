export function init(root, core) {
  const track = root.querySelector("#uc-track");
  const prev = root.querySelector("#uc-prev");
  const next = root.querySelector("#uc-next");
  if (!track) return;
  const behavior = () => (core.reduced ? "auto" : "smooth");
  const step = () => {
    const c = track.querySelector(".uc__card");
    const gap = parseFloat(getComputedStyle(track).columnGap) || 14;
    return (c ? c.getBoundingClientRect().width : 244) + gap;
  };

  function update() {
    const max = track.scrollWidth - track.clientWidth;
    prev.disabled = track.scrollLeft <= 2;
    next.disabled = track.scrollLeft >= max - 2;
  }
  track.addEventListener("scroll", update, { passive: true });
  addEventListener("resize", update);
  update();

  prev.addEventListener("click", () => track.scrollBy({ left: -step(), behavior: behavior() }));
  next.addEventListener("click", () => track.scrollBy({ left: step(), behavior: behavior() }));

  track.addEventListener("keydown", (e) => {
    if (e.target !== track) return;
    const k = e.key;
    if (k === "ArrowRight" || k === "ArrowLeft") {
      e.preventDefault();
      track.scrollBy({ left: (k === "ArrowRight" ? 1 : -1) * step(), behavior: behavior() });
    } else if (k === "Home" || k === "End") {
      e.preventDefault();
      track.scrollTo({ left: k === "Home" ? 0 : track.scrollWidth, behavior: behavior() });
    }
  });

  // Mouse drag-to-scroll
  let drag = null;
  let moved = false;
  track.addEventListener("pointerdown", (e) => {
    if (e.pointerType !== "mouse" || e.button !== 0) return;
    drag = { x: e.clientX, left: track.scrollLeft, id: e.pointerId };
    moved = false;
  });
  track.addEventListener("pointermove", (e) => {
    if (!drag || e.pointerId !== drag.id) return;
    const dx = e.clientX - drag.x;
    if (!moved && Math.abs(dx) > 6) {
      moved = true;
      track.classList.add("is-grab");
      try { track.setPointerCapture(e.pointerId); } catch (_) {}
    }
    if (moved) track.scrollLeft = drag.left - dx;
  });
  const end = (e) => {
    if (!drag || (e && e.pointerId !== drag.id)) return;
    const was = moved;
    drag = null;
    if (was) {
      // snap back on, settle to the nearest card
      const s = step();
      const target = Math.round(track.scrollLeft / s) * s;
      track.classList.remove("is-grab");
      track.scrollTo({ left: target, behavior: behavior() });
    }
  };
  track.addEventListener("pointerup", end);
  track.addEventListener("pointercancel", end);
  // a drag > 6px must not click a button
  track.addEventListener("click", (e) => {
    if (moved) { e.preventDefault(); e.stopPropagation(); moved = false; }
  }, true);

  track.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-use]");
    if (!btn) return;
    const prompt = btn.closest(".uc__card").querySelector(".uc__prompt").textContent.trim();
    core.emit("task:change", { value: prompt, source: "usecase" });
    core.emit("intake:focus", {});
  });
}
