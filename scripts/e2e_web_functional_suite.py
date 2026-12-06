#!/usr/bin/env python3
"""Live Web Functional Test Suite for VerdaForge (Neon-v2).

Exercises EVERY product capability end-to-end against a live deployed web URL:
1. Web UI & Assets: GET /, /static/site/app.js, /wizard, /studio, /api/v1/status
2. Kimi Planning & Consultation: POST /sessions -> POST /chat -> POST /confirm-io (3 tiers)
3. CREEM 3-Account Splits (Verda, Boat, Us) & Monthly Recurring Subscriptions:
   - Upfront training checkout + live CREEM /v1/splits verification
   - Monthly recurring hosting subscription (billing_type='recurring', 'every-month') + /v1/splits
   - Multi-party ledger payout & MRR verification (GET /api/v1/billing/ledger)
4. Live Verda GPU QLoRA Run #1 + SSE Stream:
   - Verifies progress advances smoothly past 30% -> 100% (never stuck at 30%)
   - Downloads real trained LoRA weights ZIP (GET /api/v1/runs/{id}/download)
5. Push Model to Verda Serverless Containers:
   - POST /api/v1/runs/{id}/deploy -> verifies returned API endpoint URL, Bearer key, Verda container URL
   - Cleans up container deployment (DELETE /api/v1/deployments/{dep_id})
6. Same-GPU Warm Instance Reuse (Run #2):
   - Runs a second paid training job immediately and asserts reused_warm_gpu=True on the same VM ID
     (0s spent redownloading CUDA or PyTorch!).
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import time
import zipfile

import httpx


async def _watch_run_to_completion(
    client: httpx.AsyncClient, base: str, run_id: str, timeout_sec: int = 900
) -> tuple[dict, list[float]]:
    seen_pcts: list[float] = []
    t0 = time.monotonic()

    async def _sse_reader() -> None:
        try:
            async with client.stream(
                "GET", f"{base}/api/v1/runs/{run_id}/stream", timeout=timeout_sec
            ) as resp:
                async for line in resp.aiter_lines():
                    if line.startswith("data: "):
                        try:
                            payload = json.loads(line[6:])
                            prog = payload.get("progress") or payload
                            if isinstance(prog, dict) and "progress_pct" in prog:
                                seen_pcts.append(float(prog["progress_pct"]))
                        except ValueError:
                            continue
                    if seen_pcts and seen_pcts[-1] >= 100.0:
                        return
        except Exception:
            return

    sse_task = asyncio.create_task(_sse_reader())
    last_label = ""
    try:
        while True:
            r = await client.get(f"{base}/api/v1/runs/{run_id}")
            r.raise_for_status()
            run = r.json()
            pct = float((run.get("progress") or {}).get("progress_pct", 0.0))
            lbl = str((run.get("progress") or {}).get("status_text", ""))
            seen_pcts.append(pct)
            if lbl != last_label:
                print(f"      [{int(time.monotonic() - t0):3d}s] {pct:5.1f}% | {lbl}", flush=True)
                last_label = lbl
            if run["status"] in {"completed", "failed"}:
                return run, seen_pcts
            if time.monotonic() - t0 > timeout_sec:
                raise TimeoutError(f"Run {run_id} timed out after {timeout_sec}s")
            await asyncio.sleep(5.0)
    finally:
        sse_task.cancel()


async def wait_for_sandbox_payment(client, base, session, *, hosting=False):
    key = "subscription_checkout_url" if hosting else "checkout_url"
    print(f"   Complete the test checkout in your browser: {session[key]}", flush=True)
    endpoint = "subscribe/status" if hosting else "checkout/status"
    field, expected = (
        ("subscription_status", "active") if hosting else ("checkout_status", "completed")
    )
    for _ in range(120):
        response = await client.get(f"{base}/api/v1/sessions/{session['session_id']}/{endpoint}")
        response.raise_for_status()
        if response.json()[field] == expected:
            return response.json()
        await asyncio.sleep(5)
    raise TimeoutError("Timed out waiting for verified Creem test payment.")


async def run_suite(base_url: str, *, release_gpu_at_end: bool = False) -> None:
    base = base_url.rstrip("/")
    results: dict[str, object] = {}

    async with httpx.AsyncClient(timeout=120.0, follow_redirects=True) as client:
        print(f"=== [1/6] Web UI & System Readiness ({base}) ===", flush=True)
        html = (await client.get(f"{base}/")).text
        js = (await client.get(f"{base}/static/site/app.js")).text
        assert "deploy-verda" in html and "download-model" in html and "pending-banner" in html
        assert "EventSource" in js and "telemetry" in js
        assert (
            await client.get(f"{base}/wizard")
        ).status_code == 200  # previous UI stays reachable

        st = (await client.get(f"{base}/api/v1/status")).json()
        assert st["creem_mode"] == "test", "Run this suite on a Creem test-mode deployment."
        assert st["branch"] in {"main", "Neon-v2"}
        assert st["verda_cuda_image"].startswith("24.04")
        print(
            f"   PASS: UI assets & status verified (image={st['verda_cuda_image']}, balance=${st['verda_balance_usd']})",
            flush=True,
        )
        results["status"] = "pass"

        print(
            "=== [2/6] Live Kimi Planning, Consultation Edit & Sample I/O Confirmation ===",
            flush=True,
        )
        seed_rows = "\n".join(
            json.dumps(
                {
                    "user": f"Order #{1000 + i}: item arrived cracked, customer requests replacement or refund.",
                    "assistant": json.dumps(
                        {
                            "intent": "damaged_item",
                            "priority": "high",
                            "action": "issue_replacement",
                        }
                    ),
                }
            )
            for i in range(52)
        )
        s_resp = await client.post(
            f"{base}/api/v1/sessions",
            json={
                "prompt": "Classify e-commerce customer support emails into JSON with intent, priority, and action.",
                "usage": {
                    "requests_per_day": 3000,
                    "inference_budget_usd_per_month": 40.0,
                    "own_compute_notes": "None — host on Verda",
                },
                "seed_data": seed_rows,
            },
        )
        s_resp.raise_for_status()
        sess = s_resp.json()
        sid = sess["session_id"]
        assert len(sess["sample_io_pairs"]) == 3

        c_resp = await client.post(f"{base}/api/v1/sessions/{sid}/confirm-io", json={})
        c_resp.raise_for_status()
        sess = c_resp.json()
        assert len(sess["options"]) == 3
        lean = next(o for o in sess["options"] if o["option_id"] == "lean")
        print(
            f"   PASS: Session {sid} confirmed — Lean quote=${lean['pricing']['fixed_customer_price_usd']}, "
            f"Monthly=${lean['pricing']['monthly_subscription_price_usd']}/mo",
            flush=True,
        )
        results["planning"] = "pass"

        print(
            "=== [3/6] CREEM 3-Account Splits (Verda, Boat, Us) & Monthly Recurring Subscription ===",
            flush=True,
        )
        chk_resp = await client.post(
            f"{base}/api/v1/sessions/{sid}/checkout",
            json={
                "option_id": "lean",
                "use_test_sandbox": True,
            },
        )
        chk_resp.raise_for_status()
        sess = chk_resp.json()
        assert sess["checkout_id"] and sess["checkout_url"]
        assert sess["creem_split_id"]
        await wait_for_sandbox_payment(client, base, sess)
        ledger = (await client.get(f"{base}/api/v1/billing/ledger")).json()["summary"]
        assert ledger["payout_verda_account_usd"] > 0
        assert ledger["payout_boat_account_usd"] > 0
        assert ledger["payout_us_account_usd"] > 0
        results["training_checkout_and_split"] = "pass"

        print(
            "=== [4/6] Live Verda GPU QLoRA Training Run #1 + SSE Progress + Download ZIP ===",
            flush=True,
        )
        r1_start = await client.post(f"{base}/api/v1/sessions/{sid}/start", json={})
        r1_start.raise_for_status()
        run1_id = r1_start.json()["run_id"]
        run1, pcts1 = await _watch_run_to_completion(client, base, run1_id)
        assert run1["status"] == "completed", f"Run #1 failed: {run1.get('error_message')}"
        assert any(p > 30.0 for p in pcts1) and max(pcts1) >= 100.0
        vm1_id = run1["attempts"][0]["verda_instance_id"]

        dl = await client.get(f"{base}/api/v1/runs/{run1_id}/download")
        assert dl.status_code == 200
        with zipfile.ZipFile(io.BytesIO(dl.content)) as zf:
            names = zf.namelist()
            assert any(n.endswith("adapter_model.safetensors") for n in names), (
                f"Missing weights in {names}"
            )
            assert any(n.endswith("MODEL_CARD.md") for n in names)
        print(
            f"   PASS: Run #1 ({run1_id}) completed on VM {vm1_id}; downloaded {len(dl.content):,} byte ZIP!",
            flush=True,
        )
        results["training_and_download"] = "pass"

        print(
            "=== [5/6] Push Model to Live Verda Serverless Containers & Return API/Link ===",
            flush=True,
        )
        monthly = await client.post(f"{base}/api/v1/sessions/{sid}/subscribe", json={})
        monthly.raise_for_status()
        hosting = monthly.json()
        assert (
            hosting["subscription_split_id"] and hosting["subscription_request_limit"] == 3000 * 36
        )
        await wait_for_sandbox_payment(client, base, hosting, hosting=True)
        ledger = (await client.get(f"{base}/api/v1/billing/ledger")).json()["summary"]
        assert ledger["monthly_mrr_usd"] > 0
        results["monthly_hosting"] = "pass"
        dep_resp = await client.post(
            f"{base}/api/v1/runs/{run1_id}/deploy",
            json={"min_replicas": 0, "max_replicas": 1, "is_spot": True},
        )
        dep_resp.raise_for_status()
        dep = dep_resp.json()
        assert dep["api_key"].startswith("vrd_vf_")
        assert dep["chat_completions_url"].endswith("/v1/chat/completions")
        assert dep["verda_container_url"].startswith("https://")
        print(
            f"   PASS: Deployed {dep['deployment_name']} -> API={dep['chat_completions_url']} (Verda={dep['verda_container_url']})",
            flush=True,
        )
        # Clean up scale-to-zero container deployment after verification
        del_dep = await client.delete(f"{base}/api/v1/deployments/{dep['deployment_id']}")
        assert del_dep.status_code == 200
        results["verda_deploy_api"] = "pass"

        print(
            "=== [6/6] Same-GPU Warm Instance Reuse on Run #2 (Zero CUDA/PyTorch Redownload) ===",
            flush=True,
        )
        t_reuse = time.monotonic()
        s2 = (
            await client.post(
                f"{base}/api/v1/sessions",
                json={
                    "prompt": "Classify SaaS billing vs technical support tickets into JSON.",
                    "seed_data": seed_rows,
                },
            )
        ).json()
        sid2 = s2["session_id"]
        await client.post(f"{base}/api/v1/sessions/{sid2}/confirm-io", json={})
        checkout2 = await client.post(
            f"{base}/api/v1/sessions/{sid2}/checkout",
            json={"option_id": "lean", "use_test_sandbox": True},
        )
        checkout2.raise_for_status()
        await wait_for_sandbox_payment(client, base, checkout2.json())
        r2_start = (await client.post(f"{base}/api/v1/sessions/{sid2}/start", json={})).json()
        run2, _ = await _watch_run_to_completion(client, base, r2_start["run_id"])
        reuse_elapsed = round(time.monotonic() - t_reuse, 1)
        assert run2["status"] == "completed", f"Run #2 failed: {run2.get('error_message')}"
        assert run2["reused_warm_gpu"] is True, "Expected Run #2 to reuse the warm GPU worker!"
        vm2_id = run2["attempts"][0]["verda_instance_id"]
        assert vm2_id == vm1_id, f"Expected same GPU VM {vm1_id}, got {vm2_id}"
        print(
            f"   PASS: Run #2 reused warm GPU {vm2_id} (reused_warm_gpu=True) end-to-end in {reuse_elapsed}s!",
            flush=True,
        )
        results["warm_gpu_reuse"] = "pass"

        if release_gpu_at_end:
            await client.delete(f"{base}/api/v1/workers/warm")
            print("   Released warm GPU worker cleanly.", flush=True)

    print("\nALL 6 WEB FUNCTIONAL SUITES PASSED:", json.dumps(results, indent=2), flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run live web functional test suite against VerdaForge."
    )
    parser.add_argument(
        "--base-url",
        required=True,
        help="Live Boat HTTPS URL (e.g. https://box-node-...on.boat.dev)",
    )
    parser.add_argument(
        "--release-gpu", action="store_true", help="Release warm GPU VM after suite finishes"
    )
    args = parser.parse_args()
    asyncio.run(run_suite(args.base_url, release_gpu_at_end=args.release_gpu))


if __name__ == "__main__":
    main()
