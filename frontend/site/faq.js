// J. faq: pill accordion (#faq), closing CTA (#start-cta), footer (#site-footer).

export function init(root, core) {
  const items = [...root.querySelectorAll(".faq__item")];
  const list = root.querySelector("#faq-list");
  const arrows = root.querySelector(".faq__arrows");
  const prev = root.querySelector("#faq-prev");
  const next = root.querySelector("#faq-next");
  
  const openItem = () => items.find((i) => i.open) || null;

  function place() {
    const cur = openItem();
    arrows.classList.toggle("is-on", !!cur);
    if (!cur) return;
    // items are position:relative, so offsetTop is already relative to the host (.faq__in); the item holds question + answer
    const c = { top: cur.offsetTop, h: cur.offsetHeight };
    const narrow = getComputedStyle(arrows).flexDirection === "row";
    arrows.style.setProperty("--ay", c.top + (narrow ? c.h : c.h / 2) + "px");
    const idx = items.indexOf(cur);
    prev.disabled = idx === 0;
    next.disabled = idx === items.length - 1;
  }

  function open(item, focusClose) {
    items.forEach((i) => {
      if (i !== item) i.open = false;
    });
    item.open = true;
    place();
    if (focusClose) item.querySelector("summary").focus({ preventScroll: false });
  }
  function close(item, returnFocus) {
    item.open = false;
    place();
    if (returnFocus) item.querySelector("summary").focus();
  }

  items.forEach((item) => {
    // JS one-open enforcement (browsers without <details name>)
    item.addEventListener("toggle", () => {
      if (item.open) items.forEach((i) => i !== item && (i.open = false));
      place();
    });
  });

  const step = (d) => {
    const cur = openItem();
    if (!cur) return;
    const n = items[items.indexOf(cur) + d];
    if (n) open(n, true);
  };
  prev.addEventListener("click", () => step(-1));
  next.addEventListener("click", () => step(1));

  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape" || e.defaultPrevented) return;
    const cur = openItem();
    if (!cur) return;
    const a = document.activeElement;
    if (a && a !== document.body && !root.contains(a)) return;
    e.preventDefault();
    close(cur, root.contains(a));
  });

  addEventListener("resize", place, { passive: true });
  if ("ResizeObserver" in window) new ResizeObserver(place).observe(list);
  place();
}

export function initCta(root, core) {
  root.querySelector("#cta-train").addEventListener("click", () => core.emit("intake:focus", {}));
}

export function initFooter(root, core) {
  const resume = root.querySelector("#foot-resume");
  resume.addEventListener("click", (e) => {
    e.preventDefault();
    core.emit("app:open", { resume: true });
  });
  core.on("app:state", (d) => {
    resume.hidden = !(d && d.hasSession);
  });
}
