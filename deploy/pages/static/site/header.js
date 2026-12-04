// header — fixed header, iOS-style mobile menu.
export function init(root, core) {
  const $ = (s) => root.querySelector(s);
  const burger = $("#hdr-burger");
  const menu = $("#hdr-menu");
  const scrim = $("[data-menu-scrim]");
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
}
