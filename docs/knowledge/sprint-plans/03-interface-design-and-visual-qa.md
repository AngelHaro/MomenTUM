# Person 3 · Interface design and visual quality

> **Written during the hackathon (3–4 Dec 2026).** Kept as the team wrote it. Since then the package moved from `backend/app/` to `src/momentum/` (modules `app.*` are now `momentum.*`, and `PYTHONPATH=backend` is no longer needed after `pip install -e .`).

[MomenTUM](https://github.com/JuliGH6/MomenTUM) · Parallel implementation plan

## Start together

Start from the same main commit. Person 1 owns backend, API schemas, training, exports and agent instructions. Person 2 owns browser behavior, API integration and functional browser tests. Person 3 owns interface design, markup, CSS, assets and visual accessibility tests. Send cross-owner changes to the owner.

On day one, agree on sample responses and a list of DOM IDs, state attributes and accessible labels. Person 2 publishes fixtures for pending payment, running, stale, failed, completed, exporting and hosted states. Person 3 can start with static mockups while Person 1 measures startup and Person 2 reproduces bugs. Preserve existing hooks during the redesign.

- **Progress** — Polling and events share run ID, increasing revision, state, stage number/count, label, overall percentage, heartbeat and error. Reserve 100% for confirmed completion.
- **Hosting** — One activation creates one deployment. Return ID, state, verified usage rates and units, endpoint, console URL and error. Restore the same deployment on refresh.
- **Mac export** — Report state, compatibility, size, checksum, URL and failure reason separately from training. Keep the adapter ZIP available.
- **Integration** — Use one real run to verify payment return, training, Verda inference and offline Mac inference. Use test payments and agreed compute limits. Record redacted evidence and clean up test resources.

Use **Claude Opus 5.5** as lead with **Sonnet subagents**. Give each subagent its own worktree and the scope below. The lead owns integration, resolves conflicts and verifies the combined result before merging. Each subagent returns changed files, tests, evidence and blockers. Use the shared contract above for cross-team requests.

**Branch** `feature/interface-design`. Own `frontend/wizard.html`, `frontend/index.html`, `frontend/wizard.css`, `frontend/styles.css`, design assets and visual tests. The lead sets the design direction, owns shared CSS tokens and reviews both surfaces together.

| Sonnet assignment | Exclusive scope |
|---|---|
| Wizard | Wizard HTML and CSS, from first brief through results |
| Studio | Studio HTML and CSS, model playground and endpoint controls |
| Visual QA | Screenshots, keyboard and accessibility checks under `tests/visual/`. Report fixes to the surface owner |

## 1. Establish the visual direction · P0

- [ ] Capture current wizard and Studio screens. Identify confusing choices, weak hierarchy, crowded forms and inconsistent spacing. Sketch desktop and mobile versions of the brief, plan comparison and results before extending the design.
- [ ] Aim for a calm, polished developer tool. Start with a warm off-white canvas, charcoal type, deep teal actions, restrained borders and generous whitespace. Use a clear sans serif for controls and monospace for endpoints, metrics and code. Adapt to existing brand assets.
- [ ] Define reusable tokens in a shared stylesheet for typography, color, spacing, focus, motion and breakpoints. Build consistent inputs, buttons, alerts, progress indicators and empty states. Use one clear primary action per decision.
- [ ] Share a DOM contract with Person 2. Keep IDs, form semantics and event targets stable. Style dynamic content through agreed classes and state attributes.

**Done when** both surfaces share a coherent hierarchy and components, and a first-time user can identify the next action on each screen.

## 2. Design the complete customer journey · P0

- [ ] Brief and planning — Give the task prompt visual priority. Make dataset upload, budget and usage easy to scan. Present sample inputs and outputs side by side on desktop and stacked on mobile, with clear edit and confirm controls.
- [ ] Plans — Align all three options by model, quality tradeoffs, training time, fixed price and estimated usage cost. Make selection visible through text and shape as well as color.
- [ ] Payment return — Show a stable verification screen on first paint. Design delayed, cancelled and failed states with recovery actions.
- [ ] Training — Use a single continuous progress bar with stage, elapsed time and last update. Show what finalization is doing at 98%. Design separate waiting, reconnecting, stale and failed states.
- [ ] Results — Make **Download for Mac** prominent and the adapter ZIP secondary. Show compatibility, size and export status. Present a single **Host on Verda** action with usage rates. Replace it with Starting, Deploying and Live states. Provide a clear console link and endpoint controls when ready.
- [ ] Studio — Keep prompt, model response and errors easy to distinguish. Make long outputs readable, prevent endpoints from breaking the layout and show copy feedback.

**Done when** every state is reviewable using fixtures, including delayed callbacks, unavailable Mac export and failed deployment. Verify the integrated flow with Person 2.

## 3. Improve Creem checkout · P1

The application opens a [Creem-hosted checkout URL](https://docs.creem.io/skills/creem-api/REFERENCE). The pre-payment and return screens belong to MomenTUM.

- [ ] Inventory available dashboard branding options and supported checkout layouts. Document provider-controlled limitations before redesigning.
- [ ] Preview logo, colors, product title and description in test mode. Coordinate product metadata with Person 1 and checkout data with Person 2.
- [ ] Redesign the order summary around the selected model, fixed charge, estimated duration and optional usage-based Verda hosting. Match checkout and return screens on mobile and desktop.

**Done when** the amount and billing frequency agree across the plan, checkout and receipt. Capture desktop and mobile screenshots of success, cancellation and failure.

## 4. Validate in real browsers · P0

- [ ] Capture before-and-after screenshots at 390, 768 and 1440 px. Check narrow layouts at 320 px, zoom at 200%, long model names, empty data and slow loading. Review Chromium, Firefox and WebKit.
- [ ] Verify keyboard navigation, visible focus, accessible names, readable contrast, reduced motion, error announcements and touch targets. Prevent page-wide horizontal scrolling and clipped actions.
- [ ] Review the integrated build with Person 2. Check the payment return recording for flashes, the progress animation for resets and the live hosting state for duplicate buttons. Redact sensitive values in screenshots.
- [ ] Deliver reviewed visual baselines, a concise list of outstanding defects and a screen-by-screen sign-off. Person 2 owns the functional test matrix.

**Done when** every major screen passes desktop and mobile review, critical actions work by keyboard and every remaining visual issue has an owner.
