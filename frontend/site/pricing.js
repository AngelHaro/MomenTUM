export function init(root, core) {
  const host = root.querySelector("#price-host");
  const toggle = root.querySelector("#price-hosting");
  const card = root.querySelector(".price");
  const sync = () => host.classList.toggle("is-on", toggle.checked);
  toggle.addEventListener("change", sync);
  sync();

  root.querySelectorAll("[data-choose]").forEach((btn) => {
    btn.addEventListener("click", () => {
      core.emit("pricing:choose", { tier: btn.dataset.choose, hosting: toggle.checked });
    });
  });

  // Count-up once, 700 ms after the card is visible. HTML already ships final numbers.
  if (core.reduced) return;
  const spans = [...root.querySelectorAll(".price__pr [data-to]")];
  core.onVisible(
    card,
    () => {
      spans.forEach((s) => (s.textContent = "0"));
      setTimeout(() => spans.forEach((s) => core.countUp(s, Number(s.dataset.to), { duration: 1400 })), 700);
    },
    { threshold: core.isPhone() ? 0.12 : 0.35 },
  );
}
