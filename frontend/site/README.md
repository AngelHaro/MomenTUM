# MomenTUM site (`/`)

Vanilla HTML, CSS and ES modules. No framework, no bundler, no dependencies.

- `../site.html` is the page served at `/`. It is **generated**: edit the partials in `sections/` and run `python scripts/build_site.py` from the repo root.
- `base.css` holds the colour tokens and the shared components (card, glass, buttons, segmented control). `core.js` holds the shared helpers (reveal, event bus).
- Each section owns `sections/<name>.html`, `<name>.css` and `<name>.js` (`export function init(root, core)`); `main.js` wires them together.
- Sections talk only through `core.emit` / `core.on` (events such as `task:change`, `intake:submit`, `pricing:choose`, `stage:open`, `flow:step`, `app:state`).
- The hero panel holds a horizontal six-step flow (brief → examples → plan → pay → train → deliver). `intake.js` owns the brief form; `app.js` owns the sliding and steps 2–6 and is a port of `../wizard.js` that keeps its element ids and API calls (sessions, checkout, runs, deployments).

- `app.js` follows the backend contract of the `new-front-end` branch. It sends `delivery_mode` at checkout (`hosted` opens a metered CREEM subscription: $0 today, training on the first invoice; `download` is a one-time payment). It starts training once payment is confirmed and retries a failed run with `?retry_failed_run=`. It polls one deployment until it is live. Prices come from the backend (`src/momentum/clients/hosting_catalog.py`).
- When the page is served from another origin, `<meta name="api-origin">` points every API call, stream and download at the backend. `python scripts/build_site.py --pages <origin>` writes that build to `deploy/pages/`.
- Test mode (`?demo=1` or `#demo`) runs every step against the fake backend in `demo.js`.

The previous UIs are still served: `/wizard` (wizard.html) and `/studio` (index.html).
