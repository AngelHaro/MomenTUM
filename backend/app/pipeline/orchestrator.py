"""Live VerdaForge orchestrator: CREEM payment verification -> Real Data Curation -> Live Verda GPU + Kimi Early Stopping -> Managed Verda Deploy."""

from __future__ import annotations

import asyncio
import logging
import re
import secrets
import time
import uuid
from collections.abc import AsyncGenerator
from typing import Any

from app.clients.creem import CreemClient, CreemError
from app.clients.huggingface import HuggingFaceClient
from app.clients.keenable import KeenableClient
from app.clients.llm import LLMClient, LLMError
from app.clients.verda_cloud import (
    VERDA_GPU_CATALOG,
    VerdaCloudClient,
    VerdaCloudError,
    build_vllm_deployment_payload,
    recommend_serving_gpu,
)
from app.config import Settings
from app.pipeline.curator import DataCurator
from app.pipeline.planner_agent import KimiPlannerAgent
from app.pipeline.prompts import KIMI_EARLY_STOP_SUPERVISOR_SYSTEM
from app.pipeline.trainer import (
    ArtifactPackager,
    generate_live_training_script,
    generate_verda_bootstrap_script,
)
from app.schemas import (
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
    TrainingAttempt,
    VerdaDeployment,
    utc_now_iso,
)
from app.storage import RunStore

logger = logging.getLogger(__name__)


def _slugify(text: str, *, max_len: int = 36) -> str:
    return (re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:max_len].strip("-")) or "slm"


class VerdaForgeOrchestrator:
    """Coordinates Kimi planning, live CREEM checkout, real-data curation, live Verda GPU jobs, and vLLM deployments."""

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

    async def stream_run_events(self, run_id: str) -> AsyncGenerator[tuple[str, dict[str, Any]], None]:
        """Yield current snapshot + all subsequent live SSE events until run completes or fails."""
        run = await self._store.get_run(run_id)
        if run is None:
            yield ("error", {"code": "not_found", "message": f"Run {run_id} not found."})
            return

        q = self.subscribe(run_id)
        try:
            yield ("run_snapshot", run.model_dump())
            if run.status in {"completed", "failed"}:
                yield ("run_complete", run.model_dump())
                return

            while True:
                try:
                    event_name, payload = await asyncio.wait_for(q.get(), timeout=20.0)
                    yield (event_name, payload)
                    if event_name in {"run_complete", "run_failed"}:
                        break
                except TimeoutError:
                    yield ("heartbeat", {"run_id": run_id, "ts": utc_now_iso()})
                    latest = await self._store.get_run(run_id)
                    if latest and latest.status in {"completed", "failed"}:
                        yield ("run_complete", latest.model_dump())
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
        updated = await self.planner.handle_chat(session, user_message=message, confirm_io=confirm_io)
        await self._store.save_session(updated)
        return updated

    async def create_session_checkout(
        self,
        *,
        session_id: str,
        option_id: str,
        public_origin: str,
        customer_email: str | None = None,
        use_test_sandbox: bool = False,
    ) -> PlanningSession:
        session = await self._store.get_session(session_id)
        if session is None:
            raise ValueError(f"Session {session_id} not found.")
        option = next((o for o in session.options if o.option_id == option_id), None)
        if option is None:
            raise ValueError("Selected option not found. Confirm sample I/O first to generate the 3 options.")

        success_url = f"{public_origin.rstrip('/')}/?session_id={session.session_id}&paid=1"
        checkout = await self._creem.create_option_checkout(
            title=f"VerdaForge: {session.task_spec.title} ({option.label})",
            description=(
                f"Fixed-price SLM fine-tuning ({option.model_id} on Verda {option.training_gpu}). "
                f"Includes data curation, Kimi early-stopping supervision, and downloadable weights."
            ),
            amount_usd=option.pricing.fixed_customer_price_usd,
            success_url=success_url,
            customer_email=customer_email,
            metadata={"session_id": session.session_id, "option_id": option.option_id},
            use_test_sandbox=use_test_sandbox,
        )

        session.selected_option_id = option.option_id
        session.checkout_id = checkout["checkout_id"]
        session.checkout_url = checkout["checkout_url"]
        session.checkout_product_id = checkout["product_id"]
        session.checkout_status = "pending"
        session.creem_mode = checkout["creem_mode"]
        session.status = "checkout_pending"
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

        use_sandbox = session.creem_mode == "test_sandbox"
        api_key, _ = await self._creem.ensure_live_api_key(force_test_sandbox=use_sandbox)
        data = await self._creem.get_checkout(
            session.checkout_id, api_key=api_key, use_test_sandbox=use_sandbox
        )
        remote_status = str(data.get("status") or "").lower()
        if remote_status in {"completed", "paid", "succeeded"}:
            await self.mark_session_paid(session)
        elif remote_status in {"expired", "canceled", "cancelled"}:
            session.checkout_status = "expired"
            session.updated_at = utc_now_iso()
            await self._store.save_session(session)
        return session

    async def mark_session_paid(self, session: PlanningSession) -> PlanningSession:
        if session.checkout_status == "completed":
            return session
        option = next((o for o in session.options if o.option_id == session.selected_option_id), None)
        session.checkout_status = "completed"
        session.status = "paid"
        session.updated_at = utc_now_iso()
        await self._store.save_session(session)

        if option is not None:
            ledger = BillingLedgerEntry(
                ledger_id=f"ldg_{uuid.uuid4().hex[:10]}",
                session_id=session.session_id,
                option_label=f"{option.label} ({option.model_id})",
                creem_checkout_id=session.checkout_id or "manual",
                creem_mode=session.creem_mode or "live",
                collected_customer_usd=option.pricing.fixed_customer_price_usd,
                creem_fee_usd=option.pricing.creem_fee_usd,
                quoted_verda_usd=option.pricing.verda_training_usd,
                keenable_usd=option.pricing.keenable_data_usd,
                kimi_token_usd=option.pricing.kimi_agent_usd,
                net_profit_usd=option.pricing.platform_margin_usd,
            )
            await self._store.save_ledger_entry(ledger)
        return session

    # ------------------------------------------------------------------
    # Step 2 & 3: Start Paid Run -> Real Data Curation -> Live Verda GPU Training
    # ------------------------------------------------------------------

    async def start_paid_run(self, *, session_id: str, public_origin: str) -> FineTuneRun:
        session = await self._store.get_session(session_id)
        if session is None:
            raise ValueError(f"Session {session_id} not found.")
        if session.checkout_status != "completed" and session.checkout_id:
            # Re-verify live with CREEM before refusing
            try:
                session = await self.verify_checkout_and_mark_paid(session_id)
            except CreemError:
                pass
        if session.checkout_status != "completed":
            raise PermissionError("CREEM payment must be completed before launching Verda GPU compute.")

        if session.run_id:
            existing = await self._store.get_run(session.run_id)
            if existing is not None and existing.status != "failed":
                return existing

        option = next((o for o in session.options if o.option_id == session.selected_option_id), None)
        if option is None:
            raise ValueError("No selected option found on this session.")

        if not self._verda.configured:
            raise RuntimeError(
                "VERDA_CLIENT_ID and VERDA_CLIENT_SECRET are required to launch live Verda Cloud GPU training."
            )

        run_id = f"run_{uuid.uuid4().hex[:10]}"
        worker_token = f"vfw_{secrets.token_urlsafe(24)}"
        sfs_mount = self._settings.verda_sfs_mount_path.rstrip("/")
        sfs_out = f"{sfs_mount}/verdaforge/{run_id}"

        run = FineTuneRun(
            run_id=run_id,
            session_id=session.session_id,
            worker_token=worker_token,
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
            self._execute_live_run_pipeline(run_id=run_id, session=session, callback_base=callback_base)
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
        gpu = VERDA_GPU_CATALOG.get(option.training_gpu) or VERDA_GPU_CATALOG["A100_40GB"]
        verda_budget_cap = option.pricing.verda_training_usd

        try:
            # --- Stage 2: Strict Real-Data Curation (User Seed -> Keenable + HF -> Last-Resort Synthetic) ---
            async def _on_cur_progress(update: ProgressUpdate) -> None:
                update.elapsed_seconds = int(time.monotonic() - start_wall)
                run.progress = update
                await self._store.save_run(run)
                await self._broadcast(run_id, "progress", update.model_dump())

            samples, ds_summary = await self.curator.curate_strict_real(
                task_spec=run.task_spec,
                confirmed_io=session.sample_io_pairs,
                seed_data=session.request.seed_data,
                seed_format=session.request.seed_data_format,
                target_samples=60,
                session_id=session.session_id,
                on_progress=_on_cur_progress,
            )
            self.packager.save_datasets(run_id, samples)
            run.dataset = ds_summary
            run.status = "provisioning"
            run.progress = ProgressUpdate(
                stage="gpu_provisioning",
                status_text=f"Dataset ready ({ds_summary.total_samples} rows). Provisioning live Verda {gpu.display_name} in {session.request.location_code}...",
                progress_pct=15.0,
                eta_seconds=option.estimated_duration_minutes * 60,
                elapsed_seconds=int(time.monotonic() - start_wall),
            )
            await self._store.save_run(run)
            await self._broadcast(run_id, "dataset_ready", ds_summary.model_dump())
            await self._broadcast(run_id, "progress", run.progress.model_dump())

            # --- Stage 3: Live Verda GPU Training + Kimi Early-Stopping / Retrain Loop ---
            current_hp = option.hyperparams.model_copy(deep=True)
            max_attempts = 2  # initial run + at most 1 Kimi-corrected retrain if budget permits
            attempt_num = 0

            while attempt_num < max_attempts:
                attempt_num += 1
                remaining_verda_budget = round(max(0.0, verda_budget_cap - run.total_accrued_verda_usd), 2)
                if attempt_num > 1 and remaining_verda_budget < 0.40:
                    break

                phase = "retrain" if attempt_num > 1 else "final"
                use_spot = option.use_spot_for_pilot and attempt_num == 1 and option.pilot_runs > 0
                hourly_rate = gpu.spot_hourly_usd if use_spot else gpu.hourly_usd

                train_script = generate_live_training_script(
                    run_id=run_id,
                    model_id=option.model_id,
                    hyperparams=current_hp,
                    sfs_output_dir=run.sfs_output_dir,
                    callback_base_url=callback_base,
                    worker_token=run.worker_token,
                    gpu_hourly_usd=hourly_rate,
                    phase=phase,
                    output_format=run.task_spec.output_format,
                )
                self._last_train_scripts[run_id] = train_script

                bootstrap = generate_verda_bootstrap_script(
                    run_id=run_id,
                    callback_base_url=callback_base,
                    worker_token=run.worker_token,
                    sfs_mount_path=self._settings.verda_sfs_mount_path.rstrip("/"),
                    hf_token=self._settings.hf_token,
                    train_script_code=train_script,
                )

                script_id = await self._verda.create_startup_script(
                    name=f"vf-{run_id}-a{attempt_num}",
                    script=bootstrap,
                )
                try:
                    inst = await self._verda.create_training_instance(
                        hostname=f"vf-{run_id[-8:]}-a{attempt_num}".replace("_", "-"),
                        description=f"VerdaForge {phase} ({option.model_id}) — {run_id}",
                        gpu=gpu,
                        startup_script_id=script_id,
                        is_spot=use_spot,
                        location_code=session.request.location_code,
                        sfs_volume_id=self._settings.verda_sfs_volume_id or None,
                    )
                except VerdaCloudError as exc:
                    if (
                        attempt_num > 1
                        and exc.status_code == 503
                        and any(a.status == "completed" for a in run.attempts)
                    ):
                        logger.warning(
                            "Verda capacity unavailable for retrain attempt %d on %s; keeping completed prior attempt.",
                            attempt_num,
                            run_id,
                        )
                        break
                    raise
                inst_id = str(inst.get("id") or "")

                attempt = TrainingAttempt(
                    attempt_number=attempt_num,
                    phase=phase,
                    model_id=option.model_id,
                    gpu_code=gpu.code,
                    instance_type=gpu.instance_type,
                    is_spot=use_spot,
                    verda_instance_id=inst_id,
                    verda_script_id=script_id,
                    hyperparams=current_hp.model_copy(deep=True),
                    status="provisioning",
                )
                run.attempts.append(attempt)
                run.status = "training"
                run.progress = ProgressUpdate(
                    stage="gpu_provisioning",
                    status_text=f"Verda GPU {gpu.instance_type} ({inst_id}) booting with SFS {self._settings.verda_sfs_mount_path}...",
                    progress_pct=22.0,
                    eta_seconds=option.estimated_duration_minutes * 60,
                    elapsed_seconds=int(time.monotonic() - start_wall),
                )
                await self._store.save_run(run)
                await self._broadcast(run_id, "attempt_started", attempt.model_dump())
                await self._broadcast(run_id, "progress", run.progress.model_dump())

                done_evt = asyncio.Event()
                self._attempt_done_events[run_id] = done_evt
                self._attempt_retrain_hps[run_id] = None
                attempt_start = time.monotonic()

                # Wait for real GPU telemetry completion OR hard timeout, always tearing down VM in finally
                max_wait_sec = self._settings.verda_max_training_minutes * 60
                try:
                    while not done_evt.is_set():
                        elapsed_att = time.monotonic() - attempt_start
                        if elapsed_att > max_wait_sec:
                            attempt.status = "stopped_early"
                            attempt.stop_reason = "wall_clock_timeout"
                            break

                        # Poll live Verda VM status while waiting for telemetry callbacks
                        if inst_id:
                            try:
                                vm_info = await self._verda.get_instance(inst_id)
                                vm_status = str(vm_info.get("status") or "").lower()
                                if vm_status in {"running", "online"} and attempt.status == "provisioning":
                                    attempt.status = "running"
                                    run.progress.status_text = (
                                        f"Verda GPU {gpu.instance_type} online — installing CUDA stack & starting QLoRA..."
                                    )
                                    run.progress.progress_pct = max(run.progress.progress_pct, 30.0)
                                    await self._store.save_run(run)
                                    await self._broadcast(run_id, "progress", run.progress.model_dump())
                                elif vm_status in {"error", "deleted", "offline", "discontinued"} and not done_evt.is_set():
                                    attempt.status = "failed"
                                    attempt.stop_reason = f"verda_vm_{vm_status}"
                                    break
                            except VerdaCloudError:
                                pass

                        try:
                            await asyncio.wait_for(
                                done_evt.wait(),
                                timeout=self._settings.verda_poll_interval_seconds,
                            )
                        except TimeoutError:
                            continue
                finally:
                    # ALWAYS terminate Verda GPU immediately to stop billing!
                    if inst_id:
                        try:
                            await self._verda.delete_instance(inst_id)
                        except VerdaCloudError as exc:
                            logger.warning("Cleanup warning deleting Verda VM %s: %s", inst_id, exc)

                # Reload latest run state updated by telemetry callbacks
                refreshed = await self._store.get_run(run_id)
                if refreshed is not None:
                    run = refreshed

                # Check if Kimi requested a hyperparameter-adjusted retrain
                next_hp = self._attempt_retrain_hps.get(run_id)
                if next_hp is not None and attempt_num < max_attempts:
                    current_hp = next_hp
                    continue
                break

            # Finalize billing ledger with actual Verda compute spend & early-stop margin savings
            run.total_kimi_usd = round(self._llm.usage.estimated_cost_usd, 4)
            run.early_stop_savings_usd = round(
                max(0.0, verda_budget_cap - run.total_accrued_verda_usd), 2
            )
            run.status = "completed" if run.attempts and run.attempts[-1].status != "failed" else "failed"
            run.completed_at = utc_now_iso()
            run.progress = ProgressUpdate(
                stage="completed" if run.status == "completed" else "failed",
                status_text=(
                    f"Fine-tuning complete on Verda {gpu.code}! Weights ready to download or deploy."
                    if run.status == "completed"
                    else f"Training stopped with error: {run.attempts[-1].stop_reason if run.attempts else 'unknown'}"
                ),
                progress_pct=100.0,
                eta_seconds=0,
                elapsed_seconds=int(time.monotonic() - start_wall),
            )
            await self._store.save_run(run)

            sess_latest = await self._store.get_session(session.session_id)
            if sess_latest is not None:
                sess_latest.status = "completed" if run.status == "completed" else "training"
                sess_latest.updated_at = utc_now_iso()
                await self._store.save_session(sess_latest)

            ledger = await self._store.get_ledger_by_session(session.session_id)
            if ledger is not None:
                ledger.accrued_verda_usd = round(run.total_accrued_verda_usd, 2)
                ledger.kimi_token_usd = round(run.total_kimi_usd, 2)
                ledger.early_stop_savings_usd = run.early_stop_savings_usd
                ledger.net_profit_usd = round(
                    ledger.collected_customer_usd
                    - ledger.creem_fee_usd
                    - ledger.accrued_verda_usd
                    - ledger.keenable_usd
                    - ledger.kimi_token_usd,
                    2,
                )
                await self._store.save_ledger_entry(ledger)

            await self._broadcast(run_id, "run_complete", run.model_dump())

        except Exception as exc:
            logger.exception("Live Verda pipeline error on run %s", run_id)
            run.status = "failed"
            run.error_message = str(exc)
            run.completed_at = utc_now_iso()
            run.progress = ProgressUpdate(
                stage="failed",
                status_text=f"Pipeline failed: {exc}",
                progress_pct=100.0,
                eta_seconds=0,
                elapsed_seconds=int(time.monotonic() - start_wall),
            )
            await self._store.save_run(run)
            await self._broadcast(run_id, "run_failed", run.model_dump())
        finally:
            self._attempt_done_events.pop(run_id, None)
            self._active_tasks.pop(run_id, None)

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
        run = await self._store.get_run(run_id)
        if run is None:
            raise ValueError(f"Run {run_id} not found.")
        if worker_token != run.worker_token:
            raise PermissionError("Invalid worker telemetry token.")

        attempt = run.attempts[-1] if run.attempts else None
        if attempt is not None:
            attempt.status = (
                "completed"
                if telemetry.status == "completed"
                else ("failed" if telemetry.status == "failed" else "running")
            )
            attempt.duration_sec = telemetry.elapsed_gpu_seconds
            attempt.accrued_verda_usd = telemetry.accrued_verda_usd
            attempt.final_train_loss = telemetry.train_loss
            if telemetry.status == "failed":
                attempt.stop_reason = telemetry.message or "The Verda training worker failed."
            if telemetry.eval_loss is not None:
                attempt.final_eval_loss = telemetry.eval_loss
            if telemetry.eval_accuracy is not None:
                attempt.final_eval_accuracy = telemetry.eval_accuracy
                run.final_accuracy = telemetry.eval_accuracy
            if telemetry.step > 0:
                attempt.loss_curve.append(
                    LossPoint(
                        step=telemetry.step,
                        epoch=telemetry.epoch,
                        train_loss=telemetry.train_loss,
                        eval_loss=telemetry.eval_loss if telemetry.eval_loss is not None else telemetry.train_loss,
                        eval_accuracy=telemetry.eval_accuracy if telemetry.eval_accuracy is not None else (run.final_accuracy or 0.0),
                    )
                )

        run.total_accrued_verda_usd = round(sum(a.accrued_verda_usd for a in run.attempts), 4)
        pct = 30.0 + min(68.0, (telemetry.step / max(1, telemetry.total_steps)) * 68.0)
        if telemetry.status == "completed":
            pct = 99.0
        run.progress = ProgressUpdate(
            stage="evaluating" if telemetry.status == "evaluating" else "training",
            status_text=telemetry.message or f"Step {telemetry.step}/{telemetry.total_steps} · loss {telemetry.train_loss:.3f}",
            progress_pct=round(pct, 1),
            eta_seconds=telemetry.eta_seconds,
            elapsed_seconds=int(telemetry.elapsed_gpu_seconds),
        )

        # Evaluate early stopping via hard budget guardrail + Kimi K3.1 Pro supervisor
        verda_cap = run.selected_option.pricing.verda_training_usd
        directive = EarlyStopDirective(action="continue", reasoning="Training progressing within budget.")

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
            directive = await self._consult_kimi_supervisor(
                run=run,
                telemetry=telemetry,
                verda_cap=verda_cap,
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

        # Fast deterministic early-stop checks + Kimi K3.1 Pro confirmation
        if self._llm.resolve_provider() != "heuristic":
            try:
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
                    if action == "stop_early_retrain" and isinstance(raw.get("new_hyperparams"), dict) and attempt:
                        hp_dict = attempt.hyperparams.model_dump()
                        hp_dict.update({k: v for k, v in raw["new_hyperparams"].items() if k in hp_dict and v is not None})
                        new_hp = Hyperparams.model_validate(hp_dict)
                    return EarlyStopDirective(
                        action=action,
                        reasoning=str(raw.get("reasoning") or "Kimi supervisor evaluated checkpoint."),
                        new_hyperparams=new_hp,
                    )
            except LLMError as exc:
                logger.info("Kimi supervisor fallback: %s", exc)

        # Deterministic guardrail fallback
        if (telemetry.eval_accuracy or 0.0) >= target_acc and telemetry.epoch >= 1.5:
            return EarlyStopDirective(
                action="stop_early_success",
                reasoning=(
                    f"Validation accuracy ({(telemetry.eval_accuracy or 0)*100:.1f}%) reached target "
                    f"({target_acc*100:.0f}%). Stopping early to preserve best weights and Verda GPU margin."
                ),
            )
        if attempt and len(attempt.loss_curve) >= 3:
            best_eval = min(p.eval_loss for p in attempt.loss_curve[:-1])
            if (telemetry.eval_loss or 0.0) > best_eval * 1.25 and attempt.attempt_number == 1:
                adjusted = attempt.hyperparams.model_copy(
                    update={
                        "learning_rate": round(attempt.hyperparams.learning_rate * 0.5, 6),
                        "warmup_ratio": 0.1,
                    }
                )
                return EarlyStopDirective(
                    action="stop_early_retrain",
                    reasoning=(
                        f"Eval loss spiked to {telemetry.eval_loss:.3f} (>25% above best {best_eval:.3f}). "
                        f"Stopping early and retraining with halved LR ({adjusted.learning_rate})."
                    ),
                    new_hyperparams=adjusted,
                )
        return EarlyStopDirective(action="continue", reasoning="Loss & accuracy improving cleanly.")

    async def process_worker_artifact_upload(
        self,
        *,
        run_id: str,
        worker_token: str,
        raw_zip_bytes: bytes,
    ) -> dict[str, Any]:
        run = await self._store.get_run(run_id)
        if run is None:
            raise ValueError(f"Run {run_id} not found.")
        if worker_token != run.worker_token:
            raise PermissionError("Invalid worker artifact token.")

        train_script = self._last_train_scripts.get(run_id, "# train_slm.py")
        _, files, size = self.packager.save_uploaded_weights(
            run=run, raw_zip_bytes=raw_zip_bytes, train_script_code=train_script
        )
        run.artifact_ready = True
        run.artifact_files = files
        run.artifact_size_bytes = size
        await self._store.save_run(run)
        await self._broadcast(
            run_id,
            "artifacts_ready",
            {"run_id": run_id, "files": files, "size_bytes": size, "download_url": f"/api/v1/runs/{run_id}/download"},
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
            raise RuntimeError("VERDA_CLIENT_ID and VERDA_CLIENT_SECRET are required for live Verda deployment.")

        gpu = (
            VERDA_GPU_CATALOG.get(deploy_req.gpu_override)
            if deploy_req.gpu_override
            else recommend_serving_gpu(run.selected_option.model_params_b)
        ) or VERDA_GPU_CATALOG["L40S"]

        dep_id = f"dep_{uuid.uuid4().hex[:10]}"
        dep_name = _slugify(
            deploy_req.deployment_name or f"vf-{run.task_spec.slug[:18]}-{dep_id[-5:]}",
            max_len=48,
        )
        merged_sfs_path = f"{run.sfs_output_dir}/merged"
        payload = build_vllm_deployment_payload(
            deployment_name=dep_name,
            model_path_or_id=merged_sfs_path if self._settings.verda_sfs_volume_id else run.selected_option.model_id,
            served_model_name=run.task_spec.slug,
            gpu=gpu,
            vllm_image=self._settings.verda_vllm_image,
            min_replicas=deploy_req.min_replicas,
            max_replicas=deploy_req.max_replicas,
            is_spot=deploy_req.is_spot,
            sfs_volume_id=self._settings.verda_sfs_volume_id or None,
            sfs_mount_path=self._settings.verda_sfs_mount_path.rstrip("/"),
        )

        created = await self._verda.deploy_serverless_container(payload)
        verda_base = str(
            created.get("endpoint_base_url")
            or created.get("endpoint_url")
            or f"https://containers.verda.com/{dep_name}"
        ).rstrip("/")

        # Issue a scoped customer API key (our gateway proxies to Verda Container with our master key)
        customer_key = f"vrd_vf_{secrets.token_urlsafe(24)}"
        customer_base = f"{public_origin.rstrip('/')}/api/v1/deployments/{dep_id}"

        deployment = VerdaDeployment(
            deployment_id=dep_id,
            run_id=run.run_id,
            deployment_name=dep_name,
            model_name=run.task_spec.slug,
            base_model_id=run.selected_option.model_id,
            sfs_weights_path=merged_sfs_path,
            status="healthy" if str(created.get("status", "")).lower() in {"running", "healthy"} else "deploying",
            gpu_type=gpu.container_compute_name,
            gpu_hourly_usd=gpu.serverless_spot_usd if deploy_req.is_spot else gpu.serverless_hourly_usd,
            min_replicas=deploy_req.min_replicas,
            max_replicas=deploy_req.max_replicas,
            is_spot=deploy_req.is_spot,
            verda_container_url=verda_base,
            customer_endpoint_url=customer_base,
            chat_completions_url=f"{customer_base}/v1/chat/completions",
            api_key=customer_key,
            verda_console_url=f"{self._settings.verda_console_url.rstrip('/')}/containers",
            verda_container_payload=payload,
        )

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
        payload = {
            "model": req.model or deployment.model_name,
            "messages": [m.model_dump() for m in req.messages],
            "temperature": req.temperature,
            "max_tokens": req.max_tokens,
            "stream": False,
        }
        return await self._verda.forward_inference(
            container_chat_url=f"{deployment.verda_container_url.rstrip('/')}/v1/chat/completions",
            payload=payload,
        )
