export function init(root, core) {
  const card = root.querySelector(".price");

  root.querySelectorAll("[data-choose]").forEach((btn) => {
    btn.addEventListener("click", () => {
      core.emit("pricing:choose", { tier: btn.dataset.choose, hosting: false }); // Verda hosting is coming soon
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
