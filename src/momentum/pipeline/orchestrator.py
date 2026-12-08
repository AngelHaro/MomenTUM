"""Orchestrates a run: checkout verification, curation, worker acquisition, supervised training and delivery."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import re
import secrets
import sys
import time
import uuid
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, BinaryIO
from weakref import WeakValueDictionary

from momentum.clients.creem import CreemClient, CreemError
from momentum.clients.hosting_catalog import training_product
from momentum.clients.huggingface import HuggingFaceClient
from momentum.clients.keenable import KeenableClient
from momentum.clients.llm import LLMClient, LLMError
from momentum.clients.verda_cloud import (
    SLM_BY_ID,
    VERDA_GPU_CATALOG,
    VerdaCloudClient,
    VerdaCloudError,
    VerdaGPUSpec,
    build_vllm_deployment_payload,
)
from momentum.config import Settings
from momentum.pipeline.curator import DataCurator, _confirmed_format
from momentum.pipeline.planner_agent import KimiPlannerAgent
from momentum.pipeline.prompts import KIMI_EARLY_STOP_SUPERVISOR_SYSTEM
from momentum.pipeline.trainer import (
    ArtifactPackager,
    generate_live_training_script,
    generate_persistent_worker_bootstrap_script,
)
from momentum.schemas import (
    BillingLedgerEntry,
    ChatCompletionRequest,
    CreateSessionRequest,
    DeployRequest,
    EarlyStopDirective,
    FineTuneRun,
    Hyperparams,
    KimiDecisionLog,
    LiveTelemetryPayload,
    LossPoint,
    PlanningSession,
    ProgressUpdate,
    SampleIOPair,
    TrainingAttempt,
    VerdaDeployment,
    utc_now_iso,
)
from momentum.storage import RunStore

logger = logging.getLogger(__name__)


# Stand-in "GPU" for local mode: the operator's own machine, at no hourly cost.
LOCAL_MACHINE = VerdaGPUSpec(
    code="LOCAL",
    display_name="this machine",
    container_compute_name="LOCAL",
    vram_gb=0,
    hourly_usd=0.0,
    spot_hourly_usd=0.0,
    serverless_hourly_usd=0.0,
    serverless_spot_usd=0.0,
    tflops_bf16=0.0,
    instance_type="local",
)


def _slugify(text: str, *, max_len: int = 36) -> str:
    return (re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:max_len].strip("-")) or "slm"


@dataclass
class WarmWorkerState:
    worker_id: str
    worker_secret: str
    instance_id: str
    script_id: str
    gpu: VerdaGPUSpec
    is_spot: bool
    location_code: str
    status: str = "booting"
    message: str = "Booting Verda GPU..."
    daemon_registered: bool = False
    env_ready: bool = False
    sfs_mounted: bool = False
    should_shutdown: bool = False
    created_at_mono: float = field(default_factory=time.monotonic)
    last_heartbeat_mono: float = field(default_factory=time.monotonic)
    idle_since_mono: float = field(default_factory=time.monotonic)
    active_run_id: str | None = None
    pending_jobs: list[dict[str, Any]] = field(default_factory=list)
    process: asyncio.subprocess.Process | None = None  # local mode only


class MomentumOrchestrator:
    """Coordinates Kimi planning, live CREEM checkout, real-data curation, warm Verda GPU reuse, and vLLM deployments."""

    def __init__(
        self,
        *,
        settings: Settings,
        keenable: KeenableClient,
        hf: HuggingFaceClient,
        llm: LLMClient,
        verda_cloud: VerdaCloudClient,
        creem: CreemClient,
        store: RunStore,
    ) -> None:
        self._settings = settings
        self._keenable = keenable
        self._hf = hf
        self._llm = llm
        self._verda = verda_cloud
        self._creem = creem
        self._store = store

        self.planner = KimiPlannerAgent(settings=settings, llm=llm, verda_cloud=verda_cloud)
        self.curator = DataCurator(
            keenable=keenable,
            hf=hf,
            llm=llm,
            sufficient_threshold=settings.user_seed_sufficient_count,
            min_viable_count=settings.min_viable_dataset_count,
            max_queries=settings.max_keenable_queries,
            max_pages=settings.max_keenable_pages,
        )
        self.packager = ArtifactPackager(runs_dir=settings.runs_dir)

        # In-memory SSE subscriber queues & live training synchronization primitives per run_id
        self._sse_queues: dict[str, list[asyncio.Queue[tuple[str, dict[str, Any]]]]] = {}
        self._attempt_done_events: dict[str, asyncio.Event] = {}
        self._attempt_retrain_hps: dict[str, Hyperparams | None] = {}
        self._active_tasks: dict[str, asyncio.Task[None]] = {}
        self._last_train_scripts: dict[str, str] = {}

        # Persistent Warm Verda GPU Worker state (reused across retrains & runs without reinstalling CUDA/PyTorch)
        self._warm_worker: WarmWorkerState | None = None
        self._worker_lock = asyncio.Lock()
        self._hosting_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
        self._start_lock = asyncio.Lock()
        self._callback_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
        self._reaper_task: asyncio.Task[None] | None = None

    def start_background_reaper(self) -> None:
        if self._reaper_task is None or self._reaper_task.done():
            self._reaper_task = asyncio.create_task(self._reap_idle_worker_loop())

    async def shutdown(self) -> None:
        if self._reaper_task and not self._reaper_task.done():
            self._reaper_task.cancel()
        await self.release_warm_worker()

    async def _reap_idle_worker_loop(self) -> None:
        while True:
            try:
                await asyncio.sleep(20.0)
                w = self._warm_worker
                if w is None or w.active_run_id or w.pending_jobs:
                    continue
                ttl = self._settings.verda_keep_warm_seconds
                if ttl <= 0 or (time.monotonic() - w.idle_since_mono) > ttl:
                    logger.info("Warm Verda GPU %s idle TTL expired; deleting VM.", w.instance_id)
                    await self.release_warm_worker()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.debug("Warm worker reaper check note: %s", exc)

    def get_warm_worker_info(self) -> dict[str, Any] | None:
        w = self._warm_worker
        if w is None:
            return None
        return {
            "worker_id": w.worker_id,
            "instance_id": w.instance_id,
            "gpu_code": w.gpu.code,
            "instance_type": w.gpu.instance_type,
            "vram_gb": w.gpu.vram_gb,
            "is_spot": w.is_spot,
            "status": w.status,
            "env_ready": w.env_ready,
            "sfs_mounted": w.sfs_mounted,
            "active_run_id": w.active_run_id,
            "queued_jobs": len(w.pending_jobs),
            "idle_seconds": int(max(0.0, time.monotonic() - w.idle_since_mono))
            if not w.active_run_id
            else 0,
            "keep_warm_ttl_seconds": self._settings.verda_keep_warm_seconds,
        }

    async def release_warm_worker(self) -> bool:
        async with self._worker_lock:
            w = self._warm_worker
            if w is None:
                return False
            await self._delete_worker_resources(w)
            self._warm_worker = None
            return True

    async def _delete_worker_resources(self, worker: WarmWorkerState) -> None:
        worker.should_shutdown = True
        worker.status = "dead"
        if worker.process is not None and worker.process.returncode is None:
            worker.process.terminate()
            try:
                await asyncio.wait_for(worker.process.wait(), timeout=10)
            except TimeoutError:
                worker.process.kill()
        for resource_id, delete in (
            (worker.instance_id, self._verda.delete_instance),
            (worker.script_id, self._verda.delete_startup_script),
        ):
            if resource_id:
                try:
                    await delete(resource_id)
                except VerdaCloudError as exc:
                    if exc.status_code != 404:
                        raise

    async def handle_worker_poll(
        self,
        *,
        worker_id: str,
        worker_secret: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        w = self._warm_worker
        if w is None or w.worker_id != worker_id:
            return {"command": "shutdown"}
        if worker_secret != w.worker_secret:
            raise PermissionError("Invalid warm worker secret.")

        now = time.monotonic()
        w.daemon_registered = True
        w.last_heartbeat_mono = now
        w.status = str(payload.get("status") or "idle")
        w.env_ready = bool(payload.get("env_ready", False))
        w.sfs_mounted = bool(payload.get("sfs_mounted", w.sfs_mounted))
        if payload.get("message"):
            w.message = str(payload["message"])

        # Stream smooth install progress to any waiting run while one-time PyTorch setup runs
        if w.status in {"booting", "installing"} and w.active_run_id:
            run = await self._store.get_run(w.active_run_id)
            if run is not None and run.status in {"provisioning", "training"}:
                elapsed_boot = now - w.created_at_mono
                pct = min(
                    39.0, max(run.progress.progress_pct, 26.0 + (elapsed_boot / 160.0) * 13.0)
                )
                run.progress = ProgressUpdate(
                    stage="gpu_provisioning",
                    status_text=w.message,
                    progress_pct=round(pct, 1),
                    eta_seconds=run.progress.eta_seconds,
                    elapsed_seconds=int(elapsed_boot),
                )
                await self._store.save_run(run)
                await self._broadcast(run.run_id, "progress", run.progress.model_dump())

        if w.status == "dead":
            if w.active_run_id:
                evt = self._attempt_done_events.get(w.active_run_id)
                run = await self._store.get_run(w.active_run_id)
                if run and run.attempts:
                    run.attempts[-1].status = "failed"
                    run.attempts[-1].stop_reason = w.message
                    await self._store.save_run(run)
                if evt:
                    evt.set()
            return {"command": "shutdown"}

        if w.should_shutdown:
            return {"command": "shutdown"}

        if w.env_ready and w.pending_jobs:
            job = w.pending_jobs.pop(0)
            w.status = "busy"
            w.active_run_id = str(job.get("run_id") or "")
            return {"command": "run_attempt", "job": job, "sleep_seconds": 1.0}

        if not w.active_run_id:
            ttl = self._settings.verda_keep_warm_seconds
            if ttl <= 0 or (now - w.idle_since_mono) > ttl:
                return {"command": "shutdown"}

        return {"command": "idle", "sleep_seconds": 2.5}

    # ------------------------------------------------------------------
    # SSE Broadcasting Helpers
    # ------------------------------------------------------------------

    def subscribe(self, run_id: str) -> asyncio.Queue[tuple[str, dict[str, Any]]]:
        q: asyncio.Queue[tuple[str, dict[str, Any]]] = asyncio.Queue()
        self._sse_queues.setdefault(run_id, []).append(q)
        return q

    def unsubscribe(self, run_id: str, q: asyncio.Queue[tuple[str, dict[str, Any]]]) -> None:
        queues = self._sse_queues.get(run_id)
        if queues and q in queues:
            queues.remove(q)

    async def _broadcast(self, run_id: str, event_name: str, payload: dict[str, Any]) -> None:
        for q in list(self._sse_queues.get(run_id) or []):
            await q.put((event_name, payload))

    async def stream_run_events(
        self, run_id: str
    ) -> AsyncGenerator[tuple[str, dict[str, Any]], None]:
        """Yield current snapshot + all subsequent live SSE events until run completes or fails."""
        q = self.subscribe(run_id)
        try:
            run = await self._store.get_run(run_id)
            if run is None:
                yield ("error", {"code": "not_found", "message": f"Run {run_id} not found."})
                return
            yield ("run_snapshot", run.model_dump(exclude={"worker_token"}))
            if run.status in {"completed", "failed"}:
                yield (
                    "run_complete" if run.status == "completed" else "run_failed",
                    run.model_dump(exclude={"worker_token"}),
                )
                return

            while True:
                try:
                    event_name, payload = await asyncio.wait_for(q.get(), timeout=20.0)
                    yield (event_name, payload)
                    if event_name in {"run_complete", "run_failed"}:
                        break
                except TimeoutError:
                    latest = await self._store.get_run(run_id)
                    if latest:
                        yield ("heartbeat", latest.progress.model_dump())
                    if latest and latest.status in {"completed", "failed"}:
                        yield (
                            "run_complete" if latest.status == "completed" else "run_failed",
                            latest.model_dump(exclude={"worker_token"}),
                        )
                        break
        finally:
            self.unsubscribe(run_id, q)

    # ------------------------------------------------------------------
    # Step 1: Kimi Planning Sessions & Live CREEM Checkout
    # ------------------------------------------------------------------

    async def create_session(self, req: CreateSessionRequest) -> PlanningSession:
        session = await self.planner.start_session(req)
        await self._store.save_session(session)
        return session

    async def chat_session(
        self, session_id: str, *, message: str, confirm_io: bool = False
    ) -> PlanningSession:
        session = await self._store.get_session(session_id)
        if session is None:
            raise ValueError(f"Session {session_id} not found.")
        updated = await self.planner.handle_chat(
            session, user_message=message, confirm_io=confirm_io
        )
        await self._store.save_session(updated)
        return updated

    async def update_sample_io(
        self, session_id: str, pairs: list[tuple[str, str]]
    ) -> PlanningSession:
        """Replace the sample Input -> Output pairs with the user's own edits (before training starts)."""
        session = await self._store.get_session(session_id)
        if session is None:
            raise ValueError(f"Session {session_id} not found.")
        if session.run_id:
            raise PermissionError(
                "Training has already started; the examples can no longer be changed."
            )
        previous = session.sample_io_pairs
        session.sample_io_pairs = [
            SampleIOPair(
                id=previous[i].id if i < len(previous) else f"io_{i + 1}",
                input_text=inp.strip(),
                output_text=out.strip(),
                rationale="Edited by the customer.",
            )
            for i, (inp, out) in enumerate(pairs)
        ]
        session.updated_at = utc_now_iso()
        await self._store.save_session(session)
        return session

    async def create_session_checkout(
        self,
        *,
        session_id: str,
        option_id: str,
        public_origin: str,
        customer_email: str | None = None,
        use_test_sandbox: bool = False,
        delivery_mode: str | None = None,
        include_monthly_subscription: bool = False,
    ) -> PlanningSession:
        session = await self._store.get_session(session_id)
        if session is None:
            raise ValueError(f"Session {session_id} not found.")
        option = next((o for o in session.options if o.option_id == option_id), None)
        if option is None:
            raise ValueError(
                "Selected option not found. Confirm sample I/O first to generate the 3 options."
            )

        if session.checkout_status == "completed":
            raise ValueError("This training session has already been purchased.")
        if include_monthly_subscription or delivery_mode == "hosted":
            raise ValueError("Verda hosting is coming soon. Choose downloadable weights.")
        split_cfg = option.pricing.upfront_split
        verda_pct = split_cfg.verda_pct if split_cfg else 50
        boat_pct = split_cfg.boat_pct if split_cfg else 8

        frontend_origin = self._settings.frontend_base_url or public_origin
        success_url = f"{frontend_origin.rstrip('/')}/?session_id={session.session_id}&paid=1"
        if self._settings.local_checkout:
            # Local mode: no payment provider. The "checkout" returns straight to the site, which
            # then confirms it through verify_checkout_and_mark_paid. No money changes hands.
            checkout = {
                "product_id": f"local_{option.option_id}",
                "creem_mode": "local",
                "checkout_id": f"local_{uuid.uuid4().hex[:10]}",
                "checkout_url": success_url,
                "split_id": None,
            }
            session.delivery_mode = delivery_mode or "download"
        elif delivery_mode is not None:
            key, mode = await self._creem.ensure_live_api_key(force_test_sandbox=use_test_sandbox)
            sandbox = mode == "test_sandbox"
            definition = training_product(option_id, option.pricing.fixed_customer_price_usd)
            pid = await self._creem.catalog_product(definition, api_key=key, sandbox=sandbox)
            if (
                session.checkout_status == "pending"
                and session.checkout_product_id == pid
                and session.creem_mode == mode
                and session.delivery_mode == delivery_mode
            ):
                return session
            split_id = await self._creem.catalog_split(
                pid, api_key=key, sandbox=sandbox, verda_pct=verda_pct, boat_pct=boat_pct
            )
            result = await self._creem.create_checkout(
                product_id=pid,
                success_url=success_url,
                customer_email=customer_email,
                api_key=key,
                use_test_sandbox=sandbox,
                metadata={"session_id": session_id, "billing_kind": delivery_mode},
                request_id=f"{session_id}-{pid}-{uuid.uuid4().hex[:8]}",
            )
            checkout = {
                "product_id": pid,
                "creem_mode": mode,
                "checkout_id": result["id"],
                "checkout_url": result["checkout_url"],
                "split_id": split_id,
            }
            session.delivery_mode = delivery_mode
            session.subscription_product_id = None
            session.subscription_checkout_id = None
            session.subscription_checkout_url = None
            session.subscription_status = "none"
            session.subscription_creem_mode = None
        else:
            checkout = await self._creem.create_option_checkout(
                title=f"MomenTUM: {session.task_spec.title} ({option.label})",
                description=(
                    f"Fixed-price SLM fine-tuning ({option.model_id} on Verda {option.training_gpu}). "
                    f"Auto-split across Verda, Boat, and MomenTUM."
                ),
                amount_usd=option.pricing.fixed_customer_price_usd,
                success_url=success_url,
                customer_email=customer_email,
                metadata={
                    "session_id": session.session_id,
                    "option_id": option.option_id,
                    "billing_kind": "training",
                },
                use_test_sandbox=use_test_sandbox,
                verda_split_pct=verda_pct,
                boat_split_pct=boat_pct,
            )

        session.selected_option_id = option.option_id
        session.checkout_id = checkout["checkout_id"]
        session.checkout_url = checkout["checkout_url"]
        session.checkout_product_id = checkout["product_id"]
        session.checkout_status = "pending"
        session.creem_mode = checkout["creem_mode"]
        session.creem_split_id = checkout.get("split_id")
        if split_cfg and checkout.get("split_id"):
            split_cfg.creem_split_id = checkout["split_id"]
        session.status = "checkout_pending"
        session.updated_at = utc_now_iso()
        await self._store.save_session(session)

        return session

    async def create_session_subscription_checkout(
        self,
        *,
        session_id: str,
        public_origin: str,
        option_id: str | None = None,
        customer_email: str | None = None,
    ) -> PlanningSession:
        async with self._hosting_locks.setdefault(session_id, asyncio.Lock()):
            return await self._create_hosting_checkout(
                session_id=session_id,
                public_origin=public_origin,
                option_id=option_id,
                customer_email=customer_email,
            )

    async def _create_hosting_checkout(
        self,
        *,
        session_id: str,
        public_origin: str,
        option_id: str | None = None,
        customer_email: str | None = None,
    ) -> PlanningSession:
        """Create a recurring monthly CREEM subscription checkout (Boat + Verda + Us split) for managed hosting."""
        session = await self._store.get_session(session_id)
        if session is None:
            raise ValueError(f"Session {session_id} not found.")
        if session.delivery_mode in {"download", "hosted"}:
            raise ValueError("Hosting is selected during plan checkout.")
        if session.checkout_status != "completed":
            raise ValueError("Complete the training checkout before subscribing to hosting.")
        if option_id and option_id != session.selected_option_id:
            raise ValueError("Hosting must use the purchased training plan.")
        run = await self._store.get_run(session.run_id) if session.run_id else None
        if not (
            run
            and run.status == "completed"
            and run.artifact_ready
            and run.sfs_synced
            and self._settings.verda_sfs_volume_id
            and self._verda.configured
            and self._settings.verda_inference_api_key
        ):
            raise ValueError(
                "Hosting checkout requires a deployable trained model and configured Verda hosting."
            )
        if await self._store.has_hosting_period(session_id):
            session.subscription_status = "active"
            return session
        if session.subscription_status == "active":
            session = await self.verify_subscription_and_mark_active(session_id)
        if session.subscription_status in {"pending", "active"}:
            return session
        option = next(o for o in session.options if o.option_id == session.selected_option_id)
        if not self._settings.creem_sandbox_api_key:
            raise ValueError("Configure test Creem billing before enabling hosted models.")
        use_test_sandbox = False

        monthly_usd = option.pricing.monthly_subscription_price_usd
        msplit = option.pricing.monthly_split
        if not msplit or not monthly_usd:
            raise ValueError("Missing quoted monthly price or split.")
        verda_pct = msplit.verda_pct
        boat_pct = msplit.boat_pct

        frontend_origin = self._settings.frontend_base_url or public_origin
        success_url = f"{frontend_origin.rstrip('/')}/?session_id={session.session_id}&sub_paid=1"
        sub_chk = await self._creem.create_monthly_subscription_checkout(
            title=f"MomenTUM Hosting: {session.task_spec.title} ({option.label})",
            description=(
                f"Monthly managed vLLM Serverless Container on Verda ({option.serving_gpu}) + Boat API gateway. "
                f"Auto-split to Verda, Boat, and MomenTUM."
            ),
            monthly_amount_usd=monthly_usd,
            success_url=success_url,
            customer_email=customer_email,
            metadata={
                "session_id": session.session_id,
                "option_id": option.option_id,
                "billing_kind": "monthly_hosting",
            },
            use_test_sandbox=use_test_sandbox,
            verda_split_pct=verda_pct,
            boat_split_pct=boat_pct,
        )

        session.subscription_request_limit = (
            session.request.usage.requests_per_day * 30 * 120 // 100
        )
        session.subscription_checkout_id = sub_chk["checkout_id"]
        session.subscription_checkout_url = sub_chk["checkout_url"]
        session.subscription_product_id = sub_chk["product_id"]
        session.subscription_status = "pending"
        session.subscription_monthly_usd = sub_chk["monthly_amount_usd"]
        session.subscription_split_id = sub_chk.get("split_id")
        session.subscription_creem_mode = sub_chk["creem_mode"]
        if msplit and sub_chk.get("split_id"):
            msplit.creem_split_id = sub_chk["split_id"]
        session.updated_at = utc_now_iso()
        await self._store.save_session(session)
        return session

    async def verify_checkout_and_mark_paid(self, session_id: str) -> PlanningSession:
        """Query live CREEM Checkout API to verify payment completion."""
        session = await self._store.get_session(session_id)
        if session is None:
            raise ValueError(f"Session {session_id} not found.")
        if session.checkout_status == "completed":
            return session
        if not session.checkout_id:
            raise ValueError("No CREEM checkout has been created for this session.")
        if session.creem_mode == "local":
            if not self._settings.local_checkout:
                raise PermissionError(
                    "This session used local checkout, which this server does not allow."
                )
            return await self.mark_session_paid(session)

        use_sandbox = session.creem_mode == "test_sandbox"
        api_key, _ = await self._creem.ensure_live_api_key(force_test_sandbox=use_sandbox)
        data = await self._creem.get_checkout(
            session.checkout_id, api_key=api_key, use_test_sandbox=use_sandbox
        )
        remote_status = str(data.get("status") or "").lower()
        if remote_status in {"completed", "paid", "succeeded"}:
            if session.delivery_mode == "hosted":
                sub = data.get("subscription")
                subscription_id = sub.get("id") if isinstance(sub, dict) else sub
                if not subscription_id:
                    raise CreemError(
                        "Awaiting the hosting subscription from Creem.", status_code=409
                    )
                subscription = await self._creem.get_subscription(
                    subscription_id, api_key=api_key, use_test_sandbox=use_sandbox
                )
                if subscription.get("status") not in {"trialing", "active", "scheduled_cancel"}:
                    raise CreemError("Hosting checkout is awaiting confirmation.", status_code=409)
                if not await self.apply_paid_hosting_period(session, subscription):
                    raise CreemError(
                        "Creem subscription does not match the selected product.", status_code=409
                    )
            else:
                await self.mark_session_paid(session)
        elif remote_status in {"expired", "canceled", "cancelled"}:
            session.checkout_status = "expired"
            session.updated_at = utc_now_iso()
            await self._store.save_session(session)
        return session

    async def verify_subscription_and_mark_active(self, session_id: str) -> PlanningSession:
        """Query live CREEM Checkout API for the monthly recurring subscription."""
        session = await self._store.get_session(session_id)
        if session is None:
            raise ValueError(f"Session {session_id} not found.")
        if await self._store.has_hosting_period(session_id):
            session.subscription_status = "active"
            return session
        if not session.subscription_checkout_id:
            raise ValueError("No monthly subscription checkout has been created for this session.")

        use_sandbox = (session.subscription_creem_mode or session.creem_mode) == "test_sandbox"
        api_key, _ = await self._creem.ensure_live_api_key(force_test_sandbox=use_sandbox)
        data = await self._creem.get_checkout(
            session.subscription_checkout_id, api_key=api_key, use_test_sandbox=use_sandbox
        )
        remote_status = str(data.get("status") or "").lower()
        sub_obj = data.get("subscription")
        sub_id = sub_obj.get("id") if isinstance(sub_obj, dict) else sub_obj
        if remote_status in {"completed", "paid", "succeeded"} and sub_id:
            subscription = await self._creem.get_subscription(
                str(sub_id), api_key=api_key, use_test_sandbox=use_sandbox
            )
            if subscription.get("status") in {"active", "scheduled_cancel"}:
                await self.apply_paid_hosting_period(session, subscription)
            elif subscription.get("status") in {"canceled", "expired"}:
                session.subscription_status = "canceled"
                await self._store.save_session(session)
        elif remote_status in {"expired", "canceled", "cancelled"}:
            session.subscription_status = "expired"
            session.updated_at = utc_now_iso()
            await self._store.save_session(session)
        return session

    async def mark_session_paid(self, session: PlanningSession) -> PlanningSession:
        if session.checkout_status == "completed":
            return session
        option = next(
            (o for o in session.options if o.option_id == session.selected_option_id), None
        )
        if (
            not option
            or not option.pricing.upfront_split
            or not session.checkout_id
            or not session.creem_mode
        ):
            raise ValueError("Missing checkout or quoted allocation.")
        session.checkout_status = "completed"
        session.status = "paid"
        session.updated_at = utc_now_iso()
        await self._store.save_session(session)

        if option is not None:
            sp = option.pricing.upfront_split
            ledger = BillingLedgerEntry(
                ledger_id=f"ldg_{session.session_id}",
                session_id=session.session_id,
                option_label=f"{option.label} ({option.model_id})",
                billing_type="onetime",
                creem_checkout_id=session.checkout_id,
                creem_mode=session.creem_mode,
                creem_split_id=session.creem_split_id,
                collected_customer_usd=option.pricing.fixed_customer_price_usd,
                creem_fee_usd=option.pricing.creem_fee_usd,
                creem_split_fee_usd=option.pricing.creem_split_fee_usd,
                quoted_verda_usd=option.pricing.verda_training_usd,
                boat_usd=option.pricing.boat_hosting_usd,
                keenable_usd=option.pricing.keenable_data_usd,
                kimi_token_usd=option.pricing.kimi_agent_usd,
                payout_verda_usd=sp.verda_amount_usd,
                payout_boat_usd=sp.boat_amount_usd,
                payout_us_usd=sp.us_amount_usd,
                net_profit_usd=option.pricing.platform_margin_usd,
            )
            await self._store.save_ledger_entry(ledger)
        return session

    async def apply_paid_hosting_period(self, session: PlanningSession, subscription: dict) -> bool:
        product = subscription.get("product")
        product_id = product.get("id") if isinstance(product, dict) else product
        if not product_id or product_id != session.subscription_product_id:
            return False
        if session.delivery_mode == "hosted":
            if session.subscription_id and session.subscription_id != subscription["id"]:
                return False
            customer = subscription.get("customer")
            customer_id = customer.get("id") if isinstance(customer, dict) else customer
            if not customer_id:
                return False
            session.hosting_customer_id = customer_id
        start = datetime.fromisoformat(subscription["current_period_start_date"])
        end = datetime.fromisoformat(subscription["current_period_end_date"])
        if not start.tzinfo or not end.tzinfo or end <= start:
            raise ValueError("Invalid Creem billing period.")
        limit = (
            session.subscription_request_limit
            or session.request.usage.requests_per_day * 30 * 120 // 100
        )
        await self._store.save_hosting_period(
            session.session_id, int(start.timestamp()), int(end.timestamp()), limit
        )
        if start <= datetime.now(UTC) < end:
            if session.delivery_mode == "hosted":
                session.subscription_id = subscription["id"]
                session.subscription_status = "active"
                session.checkout_status = "completed"
                if not session.run_id:
                    session.status = "paid"
                session.updated_at = utc_now_iso()
                await self._store.save_session(session)
            else:
                await self.mark_subscription_active(session, subscription_id=subscription["id"])
        return True

    async def mark_subscription_active(
        self, session: PlanningSession, *, subscription_id: str | None = None
    ) -> PlanningSession:
        existing_ledger = await self._store.get_ledger_by_session(
            session.session_id, billing_type="recurring_monthly"
        )
        option = next(
            (o for o in session.options if o.option_id == session.selected_option_id), None
        )
        if not (
            option
            and option.pricing.monthly_split
            and session.subscription_monthly_usd
            and session.subscription_checkout_id
            and session.subscription_creem_mode
        ):
            raise ValueError("Missing hosting checkout or quoted allocation.")
        session.subscription_status = "active"
        if subscription_id:
            session.subscription_id = subscription_id
        session.updated_at = utc_now_iso()
        await self._store.save_session(session)

        if existing_ledger is None and option is not None:
            ms = option.pricing.monthly_split
            monthly_price = session.subscription_monthly_usd
            creem_fee = ms.creem_fee_usd
            split_fee = ms.creem_split_fee_usd
            payout_verda = ms.verda_amount_usd
            payout_boat = ms.boat_amount_usd
            payout_us = ms.us_amount_usd
            ledger = BillingLedgerEntry(
                ledger_id=f"ldg_sub_{uuid.uuid4().hex[:10]}",
                session_id=session.session_id,
                run_id=session.run_id,
                option_label=f"Monthly Hosting: {option.label} ({option.model_id})",
                billing_type="recurring_monthly",
                creem_checkout_id=session.subscription_checkout_id,
                creem_mode=session.subscription_creem_mode,
                creem_split_id=session.subscription_split_id,
                collected_customer_usd=monthly_price,
                creem_fee_usd=creem_fee,
                creem_split_fee_usd=split_fee,
                quoted_verda_usd=option.pricing.estimated_monthly_inference_usd,
                accrued_verda_usd=option.pricing.estimated_monthly_inference_usd,
                boat_usd=self._settings.boat_monthly_hosting_usd,
                payout_verda_usd=payout_verda,
                payout_boat_usd=payout_boat,
                payout_us_usd=payout_us,
                net_profit_usd=payout_us,
            )
            await self._store.save_ledger_entry(ledger)
        return session

    # ------------------------------------------------------------------
    # Step 2 & 3: Start Paid Run -> Real Data Curation -> Live Verda GPU Training
    # ------------------------------------------------------------------

    async def start_paid_run(
        self, *, session_id: str, public_origin: str, retry_failed_run: str | None = None
    ) -> FineTuneRun:
        async with self._start_lock:
            return await self._start_paid_run(
                session_id=session_id,
                public_origin=public_origin,
                retry_failed_run=retry_failed_run,
            )

    async def _start_paid_run(
        self, *, session_id: str, public_origin: str, retry_failed_run: str | None = None
    ) -> FineTuneRun:
        session = await self._store.get_session(session_id)
        if session is None:
            raise ValueError(f"Session {session_id} not found.")
        marketplace = session_id.startswith("agent_")
        if marketplace:
            if not await self._store.has_marketplace_reservation(session_id, session.checkout_id):
                raise PermissionError("An active Marketplace training reservation is required.")
        elif session.checkout_status != "completed" and session.checkout_id:
            # Re-verify live with CREEM before refusing
            with contextlib.suppress(CreemError):
                session = await self.verify_checkout_and_mark_paid(session_id)
        if not marketplace and session.checkout_status != "completed":
            raise PermissionError(
                "CREEM payment must be completed before launching Verda GPU compute."
            )

        if session.run_id:
            existing = await self._store.get_run(session.run_id)
            if existing is not None and not (
                existing.run_id == retry_failed_run
                and existing.status == "failed"
                and (
                    (not existing.attempts and not existing.total_accrued_verda_usd)
                    or any(
                        message in (existing.error_message or "")
                        for message in (
                            "Shared storage is unavailable",
                            "Shared storage preflight failed",
                        )
                    )
                )
            ):
                return existing

        local_paid = session.creem_mode == "local" and self._settings.local_checkout
        if not marketplace and session.creem_mode != "test_sandbox" and not local_paid:
            raise PermissionError(
                "Start a new session and complete a test checkout to train a model."
            )

        if session.delivery_mode == "hosted" and (
            session.subscription_status != "active"
            or not await self._store.has_hosting_period(session_id)
        ):
            raise PermissionError("An active hosting subscription is required before training.")
        option = next(
            (o for o in session.options if o.option_id == session.selected_option_id), None
        )
        if option is None:
            raise ValueError("No selected option found on this session.")

        tier_limit = {"lean": 30, "balanced": 70, "max_accuracy": 150}[option.option_id]
        remaining_budget = min(
            tier_limit, session.request.budget_usd
        ) - await self._store.session_training_spend(session_id)
        if option.pricing.verda_training_usd > remaining_budget:
            raise RuntimeError(
                "Verda training estimate exceeds the approved plan or session budget."
            )
        if not self._verda.configured and not self._settings.local_compute:
            raise RuntimeError(
                "VERDA_CLIENT_ID and VERDA_CLIENT_SECRET are required to launch live Verda Cloud GPU training."
            )

        if marketplace:
            await self.mark_session_paid(session)
        run_id = session_id if marketplace else f"run_{uuid.uuid4().hex[:10]}"
        worker_token = f"vfw_{secrets.token_urlsafe(24)}"
        sfs_mount = self._settings.verda_sfs_mount_path.rstrip("/")
        sfs_out = f"{sfs_mount}/momentum/{run_id}"

        run = FineTuneRun(
            run_id=run_id,
            session_id=session.session_id,
            worker_token=worker_token,
            verda_budget_limit_usd=remaining_budget,
            status="curating",
            task_spec=session.task_spec,
            selected_option=option,
            sfs_output_dir=sfs_out,
            progress=ProgressUpdate(
                stage="data_curation",
                status_text="Starting strict real-data curation...",
                progress_pct=5.0,
                eta_seconds=option.estimated_duration_minutes * 60,
            ),
        )
        await self._store.save_run(run)

        session.run_id = run_id
        session.status = "training"
        session.updated_at = utc_now_iso()
        await self._store.save_session(session)

        ledger = await self._store.get_ledger_by_session(session.session_id)
        if ledger is not None:
            ledger.run_id = run_id
            await self._store.save_ledger_entry(ledger)

        callback_base = (
            self._settings.public_base_url
            if self._settings.public_base_url and "localhost" not in self._settings.public_base_url
            else public_origin
        )

        task = asyncio.create_task(
            self._execute_live_run_pipeline(
                run_id=run_id, session=session, callback_base=callback_base
            )
        )
        self._active_tasks[run_id] = task
        return run

    async def _execute_live_run_pipeline(
        self,
        *,
        run_id: str,
        session: PlanningSession,
        callback_base: str,
    ) -> None:
        run = await self._store.get_run(run_id)
        if run is None:
            return
        start_wall = time.monotonic()
        option = run.selected_option
        verda_budget_cap = run.verda_budget_limit_usd or option.pricing.verda_training_usd
        terminal_saved = False

        local = self._settings.local_compute
        try:
            gpu = LOCAL_MACHINE if local else VERDA_GPU_CATALOG[option.training_gpu]
            train_model_id = self._settings.local_base_model if local else option.model_id

            async def _on_cur_progress(update: ProgressUpdate) -> None:
                update.progress_pct = 5 + 0.20 * update.progress_pct
                update.elapsed_seconds = int(time.monotonic() - start_wall)
                run.progress = update
                await self._store.save_run(run)
                await self._broadcast(run_id, "progress", update.model_dump())

            prior = await self._store.latest_curated_run(session.session_id)
            cached = []
            if prior and prior.task_spec == run.task_spec and prior.selected_option == option:
                cached = self.packager.load_curated_samples(prior)
            accepts = _confirmed_format(run.task_spec, session.sample_io_pairs)
            if (
                prior
                and cached
                and len(cached) == prior.dataset.total_samples
                and all(map(accepts, cached))
            ):
                samples, ds_summary = cached, prior.dataset
            else:
                samples, ds_summary = await self.curator.curate_strict_real(
                    task_spec=run.task_spec,
                    confirmed_io=session.sample_io_pairs,
                    seed_data=session.request.seed_data,
                    seed_format=session.request.seed_data_format,
                    target_samples=option.target_dataset_examples,
                    session_id=session.session_id,
                    on_progress=_on_cur_progress,
                )
            self.packager.save_datasets(run_id, samples)
            run.dataset = ds_summary
            run.status = "provisioning"
            run.progress = ProgressUpdate(
                stage="gpu_provisioning",
                status_text=(
                    f"Dataset ready ({ds_summary.total_samples} rows). Starting the training worker on this machine..."
                    if local
                    else f"Dataset ready ({ds_summary.total_samples} rows). Provisioning live Verda {gpu.display_name} in {session.request.location_code}..."
                ),
                progress_pct=25.0,
                eta_seconds=option.estimated_duration_minutes * 60,
                elapsed_seconds=int(time.monotonic() - start_wall),
            )
            await self._store.save_run(run)
            await self._broadcast(run_id, "dataset_ready", ds_summary.model_dump())
            await self._broadcast(run_id, "progress", run.progress.model_dump())

            # --- Stage 3: Live Verda GPU Training (Reusing Warm GPU Worker across Retrains & Runs) ---
            slm_spec = SLM_BY_ID.get(option.model_id)
            min_vram_gb = slm_spec.vram_qlora_gb if slm_spec else 8
            preferred_spot = option.use_spot_for_pilot and option.pilot_runs > 0

            async def _on_prov_status(msg: str) -> None:
                run.progress = ProgressUpdate(
                    stage="gpu_provisioning",
                    status_text=msg,
                    progress_pct=max(run.progress.progress_pct, 25.0),
                    eta_seconds=option.estimated_duration_minutes * 60,
                    elapsed_seconds=int(time.monotonic() - start_wall),
                )
                await self._store.save_run(run)
                await self._broadcast(run_id, "progress", run.progress.model_dump())

            provision_start = time.monotonic()
            worker, reused_warm = await self._acquire_or_provision_worker(
                preferred_gpu=gpu,
                preferred_spot=preferred_spot,
                min_vram_gb=min_vram_gb,
                location_code=session.request.location_code,
                callback_base=callback_base,
                run_id=run_id,
                on_status=_on_prov_status,
                require_sfs=session.delivery_mode == "hosted",
            )
            logger.info(
                "run=%s provisioning_seconds=%.3f reused=%s",
                run_id,
                time.monotonic() - provision_start,
                reused_warm,
            )
            self.start_background_reaper()
            gpu = worker.gpu
            use_spot = worker.is_spot
            inst_id = worker.instance_id
            script_id = worker.script_id
            run.reused_warm_gpu = reused_warm

            current_hp = option.hyperparams.model_copy(deep=True)
            max_attempts = 2
            attempt_num = 0

            try:
                while attempt_num < max_attempts:
                    attempt_num += 1
                    remaining_verda_budget = round(
                        max(0.0, verda_budget_cap - run.total_accrued_verda_usd), 2
                    )
                    if attempt_num > 1 and remaining_verda_budget < 0.25:
                        break

                    phase = "retrain" if attempt_num > 1 else "final"
                    hourly_rate = gpu.spot_hourly_usd if use_spot else gpu.hourly_usd

                    train_script = generate_live_training_script(
                        run_id=run_id,
                        model_id=train_model_id,
                        hyperparams=current_hp,
                        max_device_batch_size=option.max_device_batch_size,
                        sfs_output_dir=run.sfs_output_dir,
                        callback_base_url=callback_base,
                        worker_token=run.worker_token,
                        gpu_hourly_usd=hourly_rate,
                        phase=phase,
                        output_format=run.task_spec.output_format,
                        require_sfs=session.delivery_mode == "hosted",
                    )
                    self._last_train_scripts[run_id] = train_script

                    attempt = TrainingAttempt(
                        attempt_number=attempt_num,
                        phase=phase,
                        model_id=train_model_id,
                        gpu_code=gpu.code,
                        instance_type=gpu.instance_type,
                        is_spot=use_spot,
                        verda_instance_id=inst_id,
                        verda_script_id=script_id,
                        hyperparams=current_hp.model_copy(deep=True),
                        status="running" if worker.env_ready else "provisioning",
                    )
                    run.artifact_ready = False
                    run.sfs_synced = False
                    run.base_revision = None
                    run.artifact_files = []
                    run.artifact_size_bytes = 0
                    run.attempts.append(attempt)
                    run.status = "training"
                    if local:
                        warm_note = (
                            f"Local training worker ready — starting attempt {attempt_num}..."
                        )
                    elif reused_warm or attempt_num > 1 or worker.env_ready:
                        warm_note = f"Reusing warm Verda GPU {gpu.instance_type} (CUDA & PyTorch already loaded — starting Attempt {attempt_num})..."
                    else:
                        warm_note = f"Verda GPU {gpu.instance_type} ({inst_id}) booting..."
                    run.progress = ProgressUpdate(
                        stage="training" if worker.env_ready else "gpu_provisioning",
                        status_text=warm_note,
                        progress_pct=40.0 if worker.env_ready else 22.0,
                        eta_seconds=option.estimated_duration_minutes * 60,
                        elapsed_seconds=int(time.monotonic() - start_wall),
                    )
                    await self._store.save_run(run)
                    await self._broadcast(run_id, "attempt_started", attempt.model_dump())
                    await self._broadcast(run_id, "progress", run.progress.model_dump())

                    done_evt = asyncio.Event()
                    self._attempt_done_events[run_id] = done_evt
                    self._attempt_retrain_hps[run_id] = None
                    worker.active_run_id = run_id
                    worker.pending_jobs.append(
                        {
                            "run_id": run_id,
                            "attempt_number": attempt_num,
                            "worker_token": run.worker_token,
                            "phase": phase,
                            "sfs_output_dir": run.sfs_output_dir,
                            "gpu_hourly_usd": hourly_rate,
                            "train_script_code": train_script,
                        }
                    )

                    attempt_start = time.monotonic()
                    max_wait_sec = self._settings.verda_max_training_minutes * 60
                    if hourly_rate > 0:
                        max_wait_sec = min(
                            max_wait_sec, 3600 * remaining_verda_budget / hourly_rate
                        )
                    while not done_evt.is_set():
                        latest = await self._store.get_run(run_id)
                        if latest is None:
                            raise RuntimeError("Run was deleted during training.")
                        run = latest
                        attempt = run.attempts[-1]
                        if attempt.status in {"completed", "failed"}:
                            break
                        age = (
                            datetime.now(UTC) - datetime.fromisoformat(run.progress.heartbeat)
                        ).total_seconds()
                        limit = (
                            self._settings.verda_upload_timeout_seconds
                            if run.progress.stage == "packaging"
                            else self._settings.verda_heartbeat_timeout_seconds
                        )
                        if age > limit:
                            worker.status = "dead"
                            raise RuntimeError(
                                f"No {run.progress.stage} heartbeat for {limit} seconds."
                            )
                        elapsed_att = time.monotonic() - attempt_start
                        if elapsed_att > max_wait_sec:
                            worker.status = "dead"
                            raise RuntimeError("Training deadline or quoted GPU budget exhausted.")

                        if inst_id:
                            try:
                                vm_info = await self._verda.get_instance(inst_id)
                                vm_status = str(vm_info.get("status") or "").lower()
                                if (
                                    vm_status in {"error", "deleted", "offline", "discontinued"}
                                    and not done_evt.is_set()
                                ):
                                    attempt.status = "failed"
                                    attempt.stop_reason = f"verda_vm_{vm_status}"
                                    worker.status = "dead"
                                    raise RuntimeError(attempt.stop_reason)
                            except VerdaCloudError:
                                pass

                        try:
                            await asyncio.wait_for(
                                done_evt.wait(),
                                timeout=self._settings.verda_poll_interval_seconds,
                            )
                        except TimeoutError:
                            continue

                    # Remove any unpopped job for this attempt (e.g. when mock tests post directly to /worker/telemetry)
                    worker.pending_jobs = [
                        j
                        for j in worker.pending_jobs
                        if not (
                            j.get("run_id") == run_id and j.get("attempt_number") == attempt_num
                        )
                    ]

                    refreshed = await self._store.get_run(run_id)
                    if refreshed is not None:
                        run = refreshed

                    next_hp = self._attempt_retrain_hps.get(run_id)
                    last = run.attempts[-1]
                    if (
                        next_hp is None
                        and last.status == "completed"
                        and run.artifact_ready
                        and last.final_eval_accuracy is not None
                        and last.final_eval_accuracy < run.task_spec.target_accuracy
                        and last.stop_reason != "stop_budget_cap"
                    ):
                        next_hp = current_hp
                    if (
                        next_hp is not None
                        and attempt_num < max_attempts
                        and worker.status != "dead"
                    ):
                        current_hp = next_hp
                        continue
                    break
            finally:
                worker.active_run_id = None
                worker.idle_since_mono = time.monotonic()
                keep_warm = (
                    worker.daemon_registered
                    and worker.status != "dead"
                    and self._settings.verda_keep_warm_seconds > 0
                )
                if not keep_warm:
                    await self.release_warm_worker()

            # Finalize billing ledger with actual Verda compute spend & early-stop margin savings
            run.total_kimi_usd = round(self._llm.usage.estimated_cost_usd, 4)
            run.early_stop_savings_usd = round(
                max(0.0, option.pricing.verda_training_usd - run.total_accrued_verda_usd), 2
            )
            last = run.attempts[-1]
            if last.status != "completed":
                run.error_message = last.stop_reason or "Training did not finish."
            elif not run.artifact_ready or not self.packager.get_zip_path(run):
                run.error_message = "Final adapter upload is missing or unreadable."
            else:
                run.error_message = None
            run.status = "failed" if run.error_message else "completed"
            run.final_accuracy = last.final_eval_accuracy
            run.completed_at = utc_now_iso()
            run.progress = ProgressUpdate(
                stage="completed" if run.status == "completed" else "failed",
                status_text=(
                    "Your model is ready to download."
                    if run.status == "completed"
                    else f"Training stopped with error: {run.error_message}"
                ),
                progress_pct=100.0 if run.status == "completed" else run.progress.progress_pct,
                eta_seconds=0,
                elapsed_seconds=int(time.monotonic() - start_wall),
            )
            await self._store.save_run(run)

            terminal_saved = True
            sess_latest = await self._store.get_session(session.session_id)
            if sess_latest is not None:
                sess_latest.status = "completed" if run.status == "completed" else "training"
                sess_latest.updated_at = utc_now_iso()
                await self._store.save_session(sess_latest)

            ledger = await self._store.get_ledger_by_session(
                session.session_id, billing_type="onetime"
            )
            if ledger is not None:
                ledger.accrued_verda_usd = round(run.total_accrued_verda_usd, 2)
                ledger.kimi_token_usd = round(run.total_kimi_usd, 2)
                ledger.early_stop_savings_usd = run.early_stop_savings_usd
                ledger.net_profit_usd = round(
                    ledger.collected_customer_usd
                    - ledger.creem_fee_usd
                    - ledger.creem_split_fee_usd
                    - ledger.accrued_verda_usd
                    - ledger.boat_usd
                    - ledger.keenable_usd
                    - ledger.kimi_token_usd,
                    2,
                )
                await self._store.save_ledger_entry(ledger)

            await self._broadcast(run_id, "progress", run.progress.model_dump())
            await self._broadcast(
                run_id,
                "run_complete" if run.status == "completed" else "run_failed",
                run.model_dump(exclude={"worker_token"}),
            )

        except Exception as exc:
            logger.exception("Live Verda pipeline error on run %s", run_id)
            if terminal_saved:
                await self._broadcast(
                    run_id,
                    "run_complete" if run.status == "completed" else "run_failed",
                    run.model_dump(exclude={"worker_token"}),
                )
                return
            run.status = "failed"
            run.error_message = str(exc)
            run.completed_at = utc_now_iso()
            run.progress = ProgressUpdate(
                stage="failed",
                status_text=f"Pipeline failed: {exc}",
                progress_pct=100.0 if run.status == "completed" else run.progress.progress_pct,
                eta_seconds=0,
                elapsed_seconds=int(time.monotonic() - start_wall),
            )
            await self._store.save_run(run)
            await self._broadcast(run_id, "progress", run.progress.model_dump())
            await self._broadcast(run_id, "run_failed", run.model_dump(exclude={"worker_token"}))
        finally:
            self._attempt_done_events.pop(run_id, None)
            self._active_tasks.pop(run_id, None)
            self._last_train_scripts.pop(run_id, None)
            self._attempt_retrain_hps.pop(run_id, None)

    async def _acquire_or_provision_worker(
        self,
        *,
        preferred_gpu: VerdaGPUSpec,
        preferred_spot: bool,
        min_vram_gb: int,
        location_code: str,
        callback_base: str,
        run_id: str,
        on_status: Any = None,
        require_sfs: bool = False,
    ) -> tuple[WarmWorkerState, bool]:
        """Return an existing warm Verda GPU worker if compatible & healthy, otherwise provision one with retries."""
        if self._settings.local_compute:
            return await self._acquire_local_worker(callback_base=callback_base, run_id=run_id)
        async with self._worker_lock:
            existing = self._warm_worker
            if existing and existing.active_run_id and existing.active_run_id != run_id:
                raise RuntimeError("Verda worker is busy with another training run.")
            if (
                existing is not None
                and existing.status != "dead"
                and existing.gpu.code == preferred_gpu.code
                and existing.location_code == location_code
            ):
                alive = True
                if existing.instance_id:
                    try:
                        vm_info = await self._verda.get_instance(existing.instance_id)
                        st = str(vm_info.get("status") or "").lower()
                        if st in {"error", "deleted", "offline", "discontinued"}:
                            alive = False
                    except VerdaCloudError:
                        alive = False
                if alive and (not require_sfs or existing.sfs_mounted):
                    logger.info(
                        "Reusing warm Verda GPU %s (%s) for run %s — zero CUDA/PyTorch reinstall!",
                        existing.instance_id,
                        existing.gpu.instance_type,
                        run_id,
                    )
                    existing.active_run_id = run_id
                    return existing, True
            if existing is not None:
                await self._delete_worker_resources(existing)
                self._warm_worker = None

            worker_id = f"wrk_{uuid.uuid4().hex[:10]}"
            worker_secret = f"vws_{secrets.token_urlsafe(24)}"
            sfs_nfs_target = await self._verda.get_sfs_nfs_target() if require_sfs else None
            if require_sfs and not sfs_nfs_target:
                raise RuntimeError(
                    "Verda did not return an NFS target for the configured shared filesystem"
                )
            bootstrap = generate_persistent_worker_bootstrap_script(
                require_sfs=require_sfs,
                worker_id=worker_id,
                worker_secret=worker_secret,
                callback_base_url=callback_base,
                sfs_mount_path=self._settings.verda_sfs_mount_path.rstrip("/"),
                sfs_nfs_target=sfs_nfs_target,
                hf_token=self._settings.hf_token,
                max_idle_seconds=max(300, self._settings.verda_keep_warm_seconds + 180),
            )
            script_id = await self._verda.create_startup_script(
                name=f"vf-{worker_id}",
                script=bootstrap,
            )
            try:
                (
                    inst,
                    chosen_gpu,
                    chosen_spot,
                ) = await self._verda.provision_training_instance_with_fallback(
                    hostname=f"vf-{worker_id}".replace("_", "-"),
                    description=f"MomenTUM Warm GPU Worker ({worker_id})",
                    preferred_gpu=preferred_gpu,
                    preferred_spot=preferred_spot,
                    min_vram_gb=min_vram_gb,
                    allow_gpu_fallback=False,
                    startup_script_id=script_id,
                    location_code=location_code,
                    sfs_volume_id=self._settings.verda_sfs_volume_id if require_sfs else "",
                    on_status=on_status,
                )
            except BaseException:
                await self._verda.delete_startup_script(script_id)
                raise
            inst_id = str(inst.get("id") or "")
            worker = WarmWorkerState(
                worker_id=worker_id,
                worker_secret=worker_secret,
                instance_id=inst_id,
                script_id=script_id,
                gpu=chosen_gpu,
                is_spot=chosen_spot,
                location_code=location_code,
                active_run_id=run_id,
            )
            self._warm_worker = worker
            return worker, False

    async def _acquire_local_worker(
        self, *, callback_base: str, run_id: str
    ) -> tuple[WarmWorkerState, bool]:
        """Start (or reuse) the worker daemon as a subprocess on this machine.

        The daemon is the same file the Verda VM runs; it polls this backend, so the rest of the
        pipeline (job queue, telemetry, early stopping, artifact upload) is unchanged.
        """
        async with self._worker_lock:
            existing = self._warm_worker
            if existing and existing.active_run_id and existing.active_run_id != run_id:
                raise RuntimeError("The local worker is busy with another training run.")
            if existing and existing.process is not None and existing.process.returncode is None:
                existing.active_run_id = run_id
                return existing, True
            if existing is not None:
                await self._delete_worker_resources(existing)
                self._warm_worker = None

            worker_id = f"wrk_{uuid.uuid4().hex[:10]}"
            worker_secret = f"vws_{secrets.token_urlsafe(24)}"
            job_root = Path(self._settings.local_job_root).resolve()
            job_root.mkdir(parents=True, exist_ok=True)
            env = {
                **os.environ,
                "PYTHONPATH": str(Path(__file__).resolve().parents[2]),
                "MOMENTUM_CALLBACK_URL": callback_base,
                "MOMENTUM_WORKER_ID": worker_id,
                "MOMENTUM_WORKER_SECRET": worker_secret,
                "MOMENTUM_MAX_IDLE_SECONDS": str(
                    max(300, self._settings.verda_keep_warm_seconds + 180)
                ),
                "MOMENTUM_TRAIN_PYTHON": self._settings.local_train_python or sys.executable,
                "MOMENTUM_JOB_ROOT": str(job_root),
                "MOMENTUM_BASE_MODEL": self._settings.local_base_model,
                "MOMENTUM_MAX_STEPS": str(self._settings.local_max_steps),
                "MOMENTUM_TELEMETRY_TIMEOUT": "300",
            }
            if self._settings.hf_token:
                env["HF_TOKEN"] = self._settings.hf_token
            log = (job_root / f"{worker_id}.log").open("ab")
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                "-m",
                "momentum.pipeline.worker_daemon",
                env=env,
                stdout=log,
                stderr=asyncio.subprocess.STDOUT,
            )
            log.close()
            logger.info(
                "Started local training worker %s (pid %s), log %s",
                worker_id,
                process.pid,
                job_root / f"{worker_id}.log",
            )
            worker = WarmWorkerState(
                worker_id=worker_id,
                worker_secret=worker_secret,
                instance_id="",
                script_id="",
                gpu=LOCAL_MACHINE,
                is_spot=False,
                location_code="local",
                status="installing",
                message="Starting the local training worker...",
                active_run_id=run_id,
                process=process,
            )
            self._warm_worker = worker
            return worker, False

    # ------------------------------------------------------------------
    # Live GPU Telemetry Receiver & Kimi K3.1 Pro Early-Stopping Supervisor
    # ------------------------------------------------------------------

    async def process_worker_telemetry(
        self,
        *,
        run_id: str,
        worker_token: str,
        telemetry: LiveTelemetryPayload,
    ) -> EarlyStopDirective:
        async with self._callback_locks.setdefault(run_id, asyncio.Lock()):
            return await self._process_worker_telemetry(
                run_id=run_id, worker_token=worker_token, telemetry=telemetry
            )

    async def _process_worker_telemetry(
        self,
        *,
        run_id: str,
        worker_token: str,
        telemetry: LiveTelemetryPayload,
    ) -> EarlyStopDirective:
        run = await self._store.get_run(run_id)
        if run is None:
            raise ValueError(f"Run {run_id} not found.")
        if worker_token != run.worker_token:
            raise PermissionError("Invalid worker telemetry token.")

        if run.status in {"completed", "failed"} or (
            run.attempts and telemetry.phase != run.attempts[-1].phase
        ):
            return EarlyStopDirective(action="continue", reasoning="Attempt already closed.")
        if run.attempts and run.attempts[-1].status in {"completed", "failed"}:
            return EarlyStopDirective(action="continue", reasoning="Completion already recorded.")
        clean_message = telemetry.message
        if "[sfs_synced]" in clean_message:
            run.sfs_synced = True
            clean_message = clean_message.replace("[sfs_synced]", "").strip()

        if telemetry.status == "completed":
            clean_message = "Training complete. Preparing your model."
        elif telemetry.status in {"training", "evaluating"}:
            clean_message = f"Training step {telemetry.step} of {telemetry.total_steps}."

        attempt = run.attempts[-1] if run.attempts else None
        if attempt is not None:
            attempt.status = (
                "completed"
                if telemetry.status == "completed"
                else ("failed" if telemetry.status == "failed" else "running")
            )
            if telemetry.device_batch_size is not None:
                attempt.device_batch_size = telemetry.device_batch_size
            if telemetry.peak_gpu_memory_pct is not None:
                attempt.peak_gpu_memory_pct = max(
                    attempt.peak_gpu_memory_pct or 0, telemetry.peak_gpu_memory_pct
                )
            attempt.duration_sec = telemetry.elapsed_gpu_seconds
            attempt.accrued_verda_usd = max(attempt.accrued_verda_usd, telemetry.accrued_verda_usd)
            if telemetry.train_loss is not None:
                attempt.final_train_loss = telemetry.train_loss
            if telemetry.status == "failed":
                attempt.stop_reason = clean_message or "The Verda training worker failed."
                run.error_message = attempt.stop_reason
            if telemetry.eval_loss is not None:
                attempt.final_eval_loss = telemetry.eval_loss
            if telemetry.status == "completed":
                run.final_accuracy = telemetry.eval_accuracy
            if telemetry.eval_accuracy is not None:
                attempt.final_eval_accuracy = telemetry.eval_accuracy
                run.final_accuracy = telemetry.eval_accuracy
            if (
                telemetry.step > 0
                and telemetry.train_loss is not None
                and telemetry.eval_loss is not None
                and telemetry.eval_accuracy is not None
            ):
                attempt.loss_curve.append(
                    LossPoint(
                        step=telemetry.step,
                        epoch=telemetry.epoch,
                        train_loss=telemetry.train_loss,
                        eval_loss=telemetry.eval_loss,
                        eval_accuracy=telemetry.eval_accuracy,
                    )
                )

        run.total_accrued_verda_usd = round(sum(a.accrued_verda_usd for a in run.attempts), 4)
        if telemetry.status == "booting":
            pct = max(run.progress.progress_pct, 41.0 if "Loading" in clean_message else 35.0)
        elif telemetry.status == "completed":
            pct = 99.0
        else:
            pct = 45.0 + min(50.0, (telemetry.step / telemetry.total_steps) * 50.0)
        run.progress = ProgressUpdate(
            stage="packaging"
            if pct >= 95
            else ("evaluating" if telemetry.status == "evaluating" else "training"),
            status_text=clean_message or f"Step {telemetry.step}/{telemetry.total_steps}",
            progress_pct=round(pct, 1),
            eta_seconds=telemetry.eta_seconds,
            elapsed_seconds=int(telemetry.elapsed_gpu_seconds),
        )

        # Evaluate early stopping via hard budget guardrail + Kimi K3.1 Pro supervisor
        verda_cap = run.verda_budget_limit_usd or run.selected_option.pricing.verda_training_usd
        directive = EarlyStopDirective(
            action="continue", reasoning="Training progressing within budget."
        )

        worker_finished = telemetry.status in {"completed", "failed"}
        if not worker_finished and run.total_accrued_verda_usd >= verda_cap * 0.90:
            directive = EarlyStopDirective(
                action="stop_budget_cap",
                reasoning=(
                    f"Accrued Verda compute (${run.total_accrued_verda_usd:.2f}) reached 90% of quoted "
                    f"Verda budget (${verda_cap:.2f}). Saving best checkpoint early to protect margin."
                ),
            )
        elif (
            not worker_finished
            and telemetry.eval_loss is not None
            and telemetry.eval_accuracy is not None
        ):
            # Early evaluation points of a short run are expected to be poor; a retrain ordered
            # there throws away the attempt before it could learn. Before that share of the
            # steps only reaching the target stops the run, which needs no model call.
            min_step = self._settings.supervisor_min_progress * telemetry.total_steps
            target = run.task_spec.target_accuracy
            if telemetry.step >= min_step:
                directive = await self._consult_kimi_supervisor(
                    run=run,
                    telemetry=telemetry,
                    verda_cap=verda_cap,
                )
            elif telemetry.eval_accuracy >= target:
                directive = EarlyStopDirective(
                    action="stop_early_success",
                    reasoning=f"Validation accuracy {telemetry.eval_accuracy:.0%} reached the target {target:.0%}.",
                )
            else:
                directive = EarlyStopDirective(
                    action="continue",
                    reasoning=(
                        f"Supervisor not consulted: step {telemetry.step} of {telemetry.total_steps} is "
                        f"before {self._settings.supervisor_min_progress:.0%} of the planned steps."
                    ),
                )

        if directive.action != "continue":
            run.kimi_decisions.append(
                KimiDecisionLog(
                    stage=f"step_{telemetry.step}",
                    action=directive.action,
                    reasoning=directive.reasoning,
                )
            )
            if attempt is not None:
                attempt.status = "stopped_early"
                attempt.stop_reason = directive.action
            if directive.action == "stop_early_retrain" and directive.new_hyperparams is not None:
                self._attempt_retrain_hps[run_id] = directive.new_hyperparams

        await self._store.save_run(run)
        if worker_finished:
            evt = self._attempt_done_events.get(run_id)
            if evt is not None:
                evt.set()
        await self._broadcast(run_id, "progress", run.progress.model_dump())
        await self._broadcast(
            run_id,
            "telemetry",
            {
                "telemetry": telemetry.model_dump(),
                "progress": run.progress.model_dump(),
                "directive": directive.model_dump(),
                "total_accrued_verda_usd": run.total_accrued_verda_usd,
            },
        )
        return directive

    async def _consult_kimi_supervisor(
        self,
        *,
        run: FineTuneRun,
        telemetry: LiveTelemetryPayload,
        verda_cap: float,
    ) -> EarlyStopDirective:
        target_acc = run.task_spec.target_accuracy
        attempt = run.attempts[-1] if run.attempts else None
        recent_curve = [p.model_dump() for p in (attempt.loss_curve[-6:] if attempt else [])]

        user_msg = (
            f"Task: {run.task_spec.title} (target_accuracy={target_acc})\n"
            f"Model: {run.selected_option.model_id} on Verda {run.selected_option.training_gpu}\n"
            f"Current Hyperparams: {attempt.hyperparams.model_dump_json() if attempt else '{}'}\n"
            f"Latest Telemetry: {telemetry.model_dump_json()}\n"
            f"Recent Curve: {recent_curve}\n"
            f"Accrued Verda USD: ${run.total_accrued_verda_usd:.2f} / Budget Cap: ${verda_cap:.2f}\n"
            f"Attempt #{attempt.attempt_number if attempt else 1} of 2."
        )
        raw = await self._llm.complete_json(
            system_prompt=KIMI_EARLY_STOP_SUPERVISOR_SYSTEM,
            user_prompt=user_msg,
            tier="fast",
            max_tokens=1600,
        )
        action = raw.get("action")
        if action in {"continue", "stop_early_success", "stop_early_retrain", "stop_budget_cap"}:
            new_hp = None
            if (
                action == "stop_early_retrain"
                and isinstance(raw.get("new_hyperparams"), dict)
                and attempt
            ):
                hp_dict = attempt.hyperparams.model_dump()
                hp_dict.update(
                    {
                        k: v
                        for k, v in raw["new_hyperparams"].items()
                        if k in hp_dict and v is not None
                    }
                )
                new_hp = Hyperparams.model_validate(hp_dict)
            return EarlyStopDirective(
                action=action,
                reasoning=raw["reasoning"],
                new_hyperparams=new_hp,
            )
        raise LLMError("Invalid training directive from the supervising model.")

    async def process_worker_artifact_upload(
        self,
        *,
        run_id: str,
        worker_token: str,
        raw_zip_bytes: bytes | BinaryIO,
        completion: LiveTelemetryPayload | None = None,
    ) -> dict[str, Any]:
        async with self._callback_locks.setdefault(run_id, asyncio.Lock()):
            return await self._process_worker_artifact_upload(
                run_id=run_id,
                worker_token=worker_token,
                raw_zip_bytes=raw_zip_bytes,
                completion=completion,
            )

    async def _process_worker_artifact_upload(
        self,
        *,
        run_id: str,
        worker_token: str,
        raw_zip_bytes: bytes | BinaryIO,
        completion: LiveTelemetryPayload | None = None,
    ) -> dict[str, Any]:
        run = await self._store.get_run(run_id)
        if run is None:
            raise ValueError(f"Run {run_id} not found.")
        if worker_token != run.worker_token:
            raise PermissionError("Invalid worker artifact token.")

        if completion and (
            completion.status != "completed"
            or not run.attempts
            or completion.phase != run.attempts[-1].phase
        ):
            raise ValueError("Completion must match the current training attempt.")
        if run.status in {"failed", "completed"}:
            if run.status == "completed" and run.artifact_ready:
                return {
                    "ok": True,
                    "files": run.artifact_files,
                    "size_bytes": run.artifact_size_bytes,
                }
            raise ValueError("Run already closed.")
        train_script = self._last_train_scripts.get(run_id, "# train_slm.py")
        _, files, size = await asyncio.to_thread(
            self.packager.save_uploaded_weights,
            run=run,
            raw_zip_bytes=raw_zip_bytes,
            train_script_code=train_script,
        )
        refreshed = await self._store.get_run(run_id)
        if refreshed is None or refreshed.status in {"failed", "completed"}:
            raise ValueError("Attempt closed while validating the adapter.")
        run = refreshed
        run.artifact_ready = True
        if completion:
            run.base_revision = completion.base_revision
        run.artifact_files = files
        run.artifact_size_bytes = size
        await self._store.save_run(run)
        await self._broadcast(
            run_id,
            "artifacts_ready",
            {
                "run_id": run_id,
                "files": files,
                "size_bytes": size,
                "download_url": f"/api/v1/runs/{run_id}/download",
            },
        )
        if completion:
            await self._process_worker_telemetry(
                run_id=run_id, worker_token=worker_token, telemetry=completion
            )
        return {"ok": True, "files": files, "size_bytes": size}

    # ------------------------------------------------------------------
    # Step 4: Managed One-Click Deploy to LIVE Verda Serverless Containers
    # ------------------------------------------------------------------

    async def deploy_on_verda(
        self,
        *,
        run_id: str,
        deploy_req: DeployRequest,
        public_origin: str,
    ) -> VerdaDeployment:
        run = await self._store.get_run(run_id)
        if run is None:
            raise ValueError(f"Run {run_id} not found.")
        if not self._verda.configured:
            raise RuntimeError(
                "VERDA_CLIENT_ID and VERDA_CLIENT_SECRET are required for live Verda deployment."
            )

        if not await self._store.has_hosting_period(run.session_id):
            session = await self._store.get_session(run.session_id)
            if (
                session
                and session.subscription_status == "active"
                and session.subscription_checkout_id
            ):
                await self.verify_subscription_and_mark_active(run.session_id)
        if not await self._store.has_hosting_period(run.session_id):
            raise RuntimeError("An active, paid monthly hosting subscription is required.")
        if run.deployment:
            return await self._store.get_deployment(run.deployment.deployment_id) or run.deployment
        if not (
            run.status == "completed"
            and run.artifact_ready
            and run.sfs_synced
            and self._settings.verda_sfs_volume_id
        ):
            raise RuntimeError(
                "Deployment requires a completed run with its validated adapter on shared storage."
            )
        if deploy_req.min_replicas > deploy_req.max_replicas:
            raise ValueError("Minimum replicas exceeds maximum replicas.")
        gpu = (
            VERDA_GPU_CATALOG[deploy_req.gpu_override]
            if deploy_req.gpu_override
            else VERDA_GPU_CATALOG[run.selected_option.serving_gpu]
        )

        dep_id = f"dep_{uuid.uuid4().hex[:10]}"
        dep_name = _slugify(
            deploy_req.deployment_name or f"vf-{run.task_spec.slug[:18]}-{dep_id[-5:]}",
            max_len=48,
        )
        adapter_sfs_path = f"{run.sfs_output_dir}/lora_adapter"
        use_lora_on_sfs = bool(self._settings.verda_sfs_volume_id and run.sfs_synced)
        sfs_weights_ref = adapter_sfs_path if use_lora_on_sfs else f"{run.sfs_output_dir}/merged"
        payload = build_vllm_deployment_payload(
            deployment_name=dep_name,
            model_path_or_id=run.selected_option.model_id,
            served_model_name=run.selected_option.model_id,
            base_revision=run.base_revision,
            gpu=gpu,
            vllm_image=self._settings.verda_vllm_image,
            min_replicas=deploy_req.min_replicas,
            max_replicas=deploy_req.max_replicas,
            is_spot=deploy_req.is_spot,
            sfs_volume_id=self._settings.verda_sfs_volume_id or None,
            sfs_mount_path=self._settings.verda_sfs_mount_path.rstrip("/"),
            lora_rank=run.attempts[-1].hyperparams.lora_r
            if run.attempts
            else run.selected_option.hyperparams.lora_r,
            lora_module_spec=f"{run.task_spec.slug}={adapter_sfs_path}"
            if use_lora_on_sfs
            else None,
        )

        # Issue a scoped customer API key (our gateway proxies to Verda Container with our master key)
        customer_key = f"vrd_vf_{secrets.token_urlsafe(24)}"
        customer_base = f"{public_origin.rstrip('/')}/api/v1/deployments/{dep_id}"

        deployment = VerdaDeployment(
            deployment_id=dep_id,
            run_id=run.run_id,
            deployment_name=dep_name,
            model_name=run.task_spec.slug,
            base_model_id=run.selected_option.model_id,
            sfs_weights_path=sfs_weights_ref,
            status="deploying",
            gpu_type=gpu.container_compute_name,
            gpu_hourly_usd=gpu.serverless_spot_usd
            if deploy_req.is_spot
            else gpu.serverless_hourly_usd,
            min_replicas=deploy_req.min_replicas,
            max_replicas=deploy_req.max_replicas,
            is_spot=deploy_req.is_spot,
            verda_container_url="",
            customer_endpoint_url=customer_base,
            chat_completions_url=f"{customer_base}/v1/chat/completions",
            api_key=customer_key,
            verda_container_payload=payload,
        )

        deployment, reserved = await self._store.reserve_deployment(deployment)
        if not reserved:
            return deployment
        try:
            created = await self._verda.deploy_serverless_container(payload)
            details = created
            if not isinstance(details, dict) or not (
                details.get("endpoint_base_url") or details.get("endpoint_url")
            ):
                details = await self._verda.get_container_deployment(dep_name)
            deployment.verda_container_url = str(
                details.get("endpoint_base_url") or details.get("endpoint_url") or ""
            ).rstrip("/")
            deployment.verda_console_url = (
                details.get("console_url") or "https://console.verda.com/containers"
            )
        except Exception as exc:
            deployment.status = "error"
            deployment.error = f"Check provider resource {dep_name} before retrying: {exc}"
            await self._store.save_deployment(deployment)
            raise
        await self._store.save_deployment(deployment)
        run.deployment = deployment
        await self._store.save_run(run)
        return deployment

    async def infer_deployed_model(
        self,
        *,
        deployment: VerdaDeployment,
        req: ChatCompletionRequest,
    ) -> dict[str, Any]:
        """Forward authenticated customer OpenAI chat completions to the live Verda Serverless Container."""
        cold_start = deployment.status == "deploying" and deployment.min_replicas == 0
        if (
            deployment.status != "healthy" and not cold_start
        ) or not deployment.verda_container_url:
            raise VerdaCloudError(deployment.error or "Deployment is not ready.", status_code=503)
        payload = {
            "model": deployment.model_name,
            "messages": [m.model_dump() for m in req.messages],
            "temperature": req.temperature,
            "max_tokens": req.max_tokens,
            "stream": False,
        }
        session_id, period_start = await self._store.reserve_hosting_request(deployment.run_id)
        try:
            session = await self._store.get_session(session_id)
            metered = session and session.delivery_mode == "hosted"
            if metered and (
                not session.hosting_customer_id
                or not session.subscription_id
                or session.subscription_status != "active"
            ):
                raise VerdaCloudError(
                    "An active metered hosting subscription is required.", status_code=402
                )
            response = await self._verda.forward_inference(
                container_chat_url=f"{deployment.verda_container_url.rstrip('/')}/v1/chat/completions",
                payload=payload,
            )
        except (Exception, asyncio.CancelledError):
            await self._store.refund_hosting_request(session_id, period_start)
            raise
        if metered:
            await self._store.queue_usage(
                session.creem_mode,
                {
                    "event_id": uuid.uuid4().hex,
                    "name": "api_call",
                    "timestamp": utc_now_iso(),
                    "customer_id": session.hosting_customer_id,
                    "properties": {
                        "subscription_id": session.subscription_id,
                        "deployment_id": deployment.deployment_id,
                    },
                },
            )
        return response
