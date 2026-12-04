// pipeline: five-step rail with the deck's five mini animations.
const STEPS = [
  ['Plan', 'Three priced plans for your task'],
  ['Pay', 'One fixed price in a CREEM checkout'],
  ['Curate', 'Your data + Keenable = your new knowledge base'],
  ['Train', 'The agent plans and supervises fine-tuning'],
  ['Deliver', 'Download the weights. Verda hosting is coming soon'],
];
const HOLD = 1700; // 5 steps ~ 8.5 s

export function init(root, core) {
  const card = root.querySelector(".pipe");
  if (!card) return;
  const tabs = [...card.querySelectorAll('[role="tab"]')];
  const items = tabs.map((t) => t.parentElement);
  const mvs = [...card.querySelectorAll(".pipe__mv")];
  const fill = card.querySelector(".pipe__line i");
  const stage = card.querySelector(".pipe__stage");
  const desc = card.querySelector("[data-desc]");
  const live = card.querySelector("[data-live]");
  let active = 0; // 1-based, 0 = none yet
  let token = 0; // cancels autoplay
  let started = false;
  const visited = new Set();

  // scale the 300x200 design box to the stage
  const fit = () => {
    const s = Math.min(stage.clientWidth / 300, stage.clientHeight / 200, 1.1);
    stage.style.setProperty("--pipe-s", s.toFixed(3));
  };
  fit();
  if ("ResizeObserver" in window) new ResizeObserver(fit).observe(stage);
  else addEventListener("resize", fit);

  function setDesc(k, instant) {
    const txt = STEPS[k - 1][1];
    if (instant || core.reduced) { desc.textContent = txt; return; }
    desc.classList.add("swap");
    setTimeout(() => { desc.textContent = txt; desc.classList.remove("swap"); }, 160);
  }

  function replay(mv) {
    mv.classList.remove("go");
    void mv.offsetWidth; // force reflow so the CSS transitions restart
    mv.classList.add("go");
  }

  function show(k, { fillMs, announce } = {}) {
    const first = active === 0;
    active = k;
    visited.add(k);
    if (core.reduced) for (let i = 1; i <= 5; i++) visited.add(i);
    items.forEach((li, i) => {
      const n = i + 1;
      li.classList.toggle("go", n === k);
      li.classList.toggle("done", n !== k && visited.has(n));
      tabs[i].setAttribute("aria-selected", n === k ? "true" : "false");
      tabs[i].tabIndex = n === k ? 0 : -1;
    });
    stage.setAttribute("aria-labelledby", "pipe-tab-" + k);
    const frac = core.reduced ? 1 : (k - 1) / 4;
    if (fillMs != null) fill.style.transitionDuration = fillMs + "ms";
    fill.style.transform = "scaleX(" + frac + ")";
    mvs.forEach((mv, i) => {
      const on = i + 1 === k;
      mv.classList.toggle("on", on);
      if (!on) mv.classList.remove("go");
    });
    const mv = mvs[k - 1];
    if (core.reduced) mv.classList.add("go");
    else replay(mv);
    setDesc(k, first);
    if (announce) live.textContent = "Step " + k + ": " + STEPS[k - 1][0] + ". " + STEPS[k - 1][1];
  }

  function userPick(k, focus) {
    token++; // stop autoplay
    started = true;
    show(k, { fillMs: core.reduced ? 0 : 600, announce: true });
    if (focus) tabs[k - 1].focus();
  }

  tabs.forEach((t, i) => t.addEventListener("click", () => userPick(i + 1)));
  card.querySelector(".pipe__rail").addEventListener("keydown", (e) => {
    const cur = tabs.indexOf(document.activeElement);
    if (cur < 0) return;
    let n = -1;
    if (e.key === "ArrowRight" || e.key === "ArrowDown") n = (cur + 1) % 5;
    else if (e.key === "ArrowLeft" || e.key === "ArrowUp") n = (cur + 4) % 5;
    else if (e.key === "Home") n = 0;
    else if (e.key === "End") n = 4;
    if (n < 0) return;
    e.preventDefault();
    userPick(n + 1, true);
  });

  // initial frame
  desc.textContent = STEPS[0][1];
  if (core.reduced) {
    show(1, {});
    return;
  }
  mvs[0].classList.add("on"); // step 1 mini waits in its start frame

  async function autoplay() {
    const my = ++token;
    await core.wait(500);
    for (let k = 1; k <= 5; k++) {
      if (my !== token) return;
      show(k, { fillMs: 1000 });
      await core.wait(HOLD);
    }
  }

  core.onVisible(card, () => {
    if (started) return;
    started = true;
    autoplay();
  }, { threshold: core.isPhone() ? 0.12 : 0.35 });
}
