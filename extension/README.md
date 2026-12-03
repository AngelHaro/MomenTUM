# LiveVerify Chrome Extension (Manifest V3)

Verify prices, Black Friday discounts, Terms of Service, political claims, and news on **any live webpage** (including JS-rendered storefronts like Nike or Amazon) in one click.

## Load Locally in Chrome

1. Open `chrome://extensions` in Chrome / Brave / Arc.
2. Enable **Developer mode** (top right).
3. Click **Load unpacked** and select this `extension/` folder.
4. Click the LiveVerify icon, click the gear icon (`⚙`), and paste your **LiveVerify Server URL** (e.g., your live Boat HTTPS URL or `http://localhost:8000`).
5. Visit any product, pricing, ToS, or news page and click **Verify Visible Page Live** — the extension captures the live rendered DOM (`document.body.innerText`, including JS-rendered `€`/`$` prices) and streams real-time verdicts!
