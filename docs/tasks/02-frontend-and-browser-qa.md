# Person 2 · Checkout, results and real-browser QA

[MomenTUM main at edcc1c9](https://github.com/JuliGH6/MomenTUM/tree/edcc1c9) · Implementation plan only

## Agree once, then work in parallel

Spend 30 minutes agreeing on these proposed additions to the existing API. Person 1 owns backend changes. Person 2 owns the browser experience and can start with fixtures immediately. Preserve existing clients and the adapter ZIP.

- **Progress** — Use the same snapshot for polling and server-sent events. Include run ID, increasing revision, state, stage number and count, stage label, overall percentage, last heartbeat and actionable error. Ignore stale revisions. Only successful completion earns 100%.
- **Deployment** — Agree on deployment ID, readiness, endpoint, console link and error fields. Starting a deployment twice for the same request must reuse the original result.
- **Mac export** — Report availability separately from training. Return state (unavailable, preparing, ready or failed), compatibility, byte size, checksum, download URL when ready and a reason when unavailable. Export failure must leave the original download usable.
- **Integration** — Share fixtures for running, stale, failed and complete jobs on day one. Before release, use the same real training run to verify paid return, completion, Verda inference and offline Mac inference. Record run ID, timings and redacted evidence. Use test payments and agreed compute limits.

**Branch** `feature/customer-experience` · Own `frontend/`, browser tests and checkout branding. Send backend findings to Person 1 with reproduction steps and redacted request details.

## 1. Restore the correct page after payment · P0

- [ ] Record the current return flow in `frontend/wizard.js`. Inspect initial markup, session restoration, renderSession, goTo, verifyPayment and watchRun. Test both paid and sub_paid returns.
- [ ] Show a neutral verification view before any wizard pane paints. Restore the session and resolve the destination once. Treat query parameters only as hints. Use server-verified payment status.
- [ ] Open the final dashboard directly for paid customers. Show active training or completed results as appropriate. Restore the existing Verda hosting state without starting another deployment. Handle delayed confirmation, cancellation, failure and retry.
- [ ] Test refresh, Back, repeated callbacks and two open tabs. Confirm one training run and no repeated purchase.

**Done when** a browser recording under slow network conditions shows no earlier wizard pages, and completed customers land directly on results.

## 2. Unify Verda hosting and repair the output controls · P0

### One hosting action and usage-based pricing

- [ ] Replace the separate Hosting and Push to Verda options with one **Host on Verda** section and one action. Explain that deploying the model starts hosting. Keep local downloads independent.
- [ ] Separate the fixed training charge from usage-based hosting. Show verified billing units and rates before activation. Label any monthly projection as an estimate and state the usage assumptions. Check the existing subscription flow with Person 1. Reconcile any fixed recurring charge with actual metering before release. Never present a fixed charge as usage-based.
- [ ] On click, immediately replace the action with **Starting…**, then **Deploying…**. Track the deployment ID until ready or failed. When ready, show **Live**, endpoint and console controls. Remove the original push button and any lingering “Deploy” label. Restore this state after refresh.
- [ ] If status updates stop, recheck the existing deployment before offering a retry. Show an actionable error for a confirmed failure. Test double-clicks, slow responses, reconnects and refreshes. Verify a single deployment and billing activation.
- [ ] Fix the broken **Console** link (`#deploy-console-link`). Verify the destination against the actual Verda console for the current deployment, distinct from the inference URL. Test signed-in and signed-out navigation. If no valid destination exists, show a clear fallback instead of a dead link.

**Done when** one action starts hosting, the displayed price matches usage-based billing, the live state survives reload and Console opens the correct Verda resource.

### Output and inference

The report does not uniquely identify the control. Trace both the final wizard and Studio before deciding which handler needs repair.

- [ ] Reproduce with a completed run. Inspect `#deploy-verda`, the container and console links, copy actions and Studio’s `#play-output` flow in `wizard.js` and `app.js`. Record the failing click, expected result, console error and network response.
- [ ] Check event binding, disabled states, active run ID and readiness. Distinguish deployment creation, opening the console and requesting a model response.
- [ ] Show immediate feedback, prevent duplicate submissions and recover after errors. Surface actionable messages for unavailable endpoints. Send any API defect to Person 1.
- [ ] Add browser regression tests for the exact broken control, refresh during deployment, failed deployment and successful inference.

**Done when** a real click produces the intended visible result, the deployed model answers a test prompt in Studio, and repeated clicks do not create extra deployments. Redact keys from evidence.

## 3. Show one continuous progress bar · P0

- [ ] Route polling and event updates through a single renderer keyed by run ID and revision. Use overall progress for the bar. Show stage number, label, elapsed time and last update separately.
- [ ] Animate between confirmed values. Never reset to zero at a stage change or show 100% for a local stage. Restore the latest snapshot on refresh.
- [ ] Simulate reordered events, lost completion, disconnected streams, a stale heartbeat at 6/6 and 98%, and a genuine failure. Reconnect and poll for authoritative status. Display finalization details or recovery actions.
- [ ] Transition to results once on confirmed completion. Avoid duplicate listeners and polling timers.

**Done when** a recorded run never moves backward or reaches 100% early, and a lost event cannot leave the user staring at 98% indefinitely.

## 4. Add Download for Mac · P0

- [ ] Add a prominent **Download for Mac** action beside **Download adapter ZIP** on results surfaces. Explain that the Mac package includes the trained model and local app.
- [ ] Show supported chip, minimum macOS, memory, disk space and download size from server metadata. Show preparing, ready, retry and unsupported states independently of training progress.
- [ ] Give concise instructions to open the disk image, launch the app and enter a prompt. Avoid sending users to Terminal or asking them to disable macOS protections.
- [ ] Test preparation, refresh, failed export, retry, successful download and original ZIP fallback. Verify downloaded size and checksum against the release candidate.

**Done when** a tester downloads from the browser on a clean supported Mac, opens the app normally and gets an offline answer without installing dependencies. Record the native launch separately from browser automation.

## 5. Improve Creem checkout · P1

The application opens a [Creem-hosted checkout URL](https://docs.creem.io/skills/creem-api/REFERENCE). The pre-payment and return screens belong to MomenTUM.

- [ ] Inventory available dashboard branding options and supported checkout layouts. Document provider-controlled limitations before redesigning.
- [ ] Preview logo, colors, product title and description in test mode. Coordinate product metadata changes with Person 1.
- [ ] Redesign the order summary around the selected model, fixed charge, estimated duration and optional usage-based Verda hosting. Match checkout and return screens on mobile and desktop.

**Done when** the amount and billing frequency agree across the plan, checkout and receipt. Capture desktop and mobile screenshots of success, cancellation and failure.

## 6. Cover every feature in a real browser · Start on day one

Keep `scripts/e2e_web_functional_suite.py` as complementary HTTP coverage. Build a Playwright suite and inventory every visible action on both the wizard and Studio. Map each to a test ID, expected result, browser, status and evidence.

| Area | Required journeys |
|---|---|
| Entry and inputs | Navigation, validation, budget and usage fields, pasted data, CSV, JSON, JSONL, invalid uploads |
| Planning | Clarifying chat, sample edits, rejection, confirmation, three quotes, negotiation and selection |
| Billing | Hosted test checkout, cancellation, delayed return, subscription, ledger and displayed totals |
| Training | All stages, warm reuse, errors, refresh, reconnect, stale 98%, completion and results |
| Artifacts | Adapter ZIP contents, Mac package download, unavailable and failed export |
| Verda and Studio | Deploy, readiness, links, copy buttons, actual inference, output, error handling and cleanup |
| Recovery and layout | Back, reload, duplicate tabs, slow network, keyboard navigation and mobile layout |

- [ ] Run Chromium, Firefox and WebKit with desktop and mobile viewports. Check actual Safari on Mac for payment return and download behavior.
- [ ] Use fixtures for deterministic failures and parallel development. Verify the integrated journey in a real browser against staging with Creem test mode and a budgeted live GPU run.
- [ ] Capture redacted traces and screenshots on failure. Add a regression for every confirmed defect. Mark untested or blocked journeys explicitly.

**Release evidence** — Deliver the coverage matrix, automated suite, before/after recordings, integration run ID and Mac smoke-test result. Confirm billable test resources were released with Person 1.
