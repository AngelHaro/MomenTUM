"""Buyer-facing Marketplace training API and its persistent submission queue."""

import asyncio
import json
import logging
import sys
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, StringConstraints, ValidationError

from momentum.api.runs import download_model_weights
from momentum.schemas import CreateSessionRequest, SampleIOPair

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/v1", tags=["Marketplace training"])
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=16000)]
Identifier = Annotated[str, StringConstraints(min_length=1, max_length=256)]


class Order(BaseModel):
    id: Identifier
    status: str | None = None


class GrantRequest(BaseModel):
    grantId: Identifier  # noqa: N815 (Creem's field name)
    operationId: Identifier  # noqa: N815 (Creem's field name)
    productId: Identifier  # noqa: N815 (Creem's field name)
    action: Literal["provision", "top_up", "revoke", "revoke_credit"]
    test: bool = False
    order: Order | None = None


class Example(BaseModel):
    input: Text
    output: Text


class TrainingRequest(BaseModel):
    task: Annotated[str, StringConstraints(strip_whitespace=True, min_length=10, max_length=4000)]
    examples: list[Example] = Field(min_length=1, max_length=500)

    def session_request(self):
        seeds = [{"user": pair.input, "assistant": pair.output} for pair in self.examples]
        return CreateSessionRequest(
            prompt=self.task,
            seed_data=json.dumps(seeds, ensure_ascii=False),
            seed_data_format="json",
            budget_usd=50,
        )


async def buyer(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(HTTPBearer(auto_error=False)),
):
    if not credentials:
        raise HTTPException(401, "Marketplace bearer key required")
    return await request.app.state.marketplace.account(credentials.credentials)


@router.get("/me")
async def me(account=Depends(buyer)):
    return {"remaining_runs": account[2], "tier": "small", "test": bool(account[1])}


@router.post("/train", status_code=202)
async def train(
    payload: TrainingRequest,
    request: Request,
    idempotency_key: Annotated[str, Header(min_length=1, max_length=128)],
    account=Depends(buyer),
):
    if account[1]:
        raise HTTPException(403, "Marketplace review keys cannot launch compute")
    try:
        payload.session_request()
    except ValidationError:
        raise HTTPException(
            422, "Combined training examples exceed the dataset size limit"
        ) from None
    state = request.app.state
    job = await state.marketplace.reserve(
        account[0],
        idempotency_key,
        payload.model_dump_json(),
        state.settings.marketplace_listing_url,
    )
    return {"job_id": job, "status_url": f"/v1/jobs/{job}"}


@router.get("/jobs/{job}")
async def status(job: str, request: Request, account=Depends(buyer)):
    state = request.app.state
    phase = await state.marketplace.job(account[0], job)
    run = await state.store.get_run(job)
    return {
        "job_id": job,
        "status": run.status if run else phase,
        "progress_pct": run.progress.progress_pct if run else 0,
        "download_url": f"/v1/jobs/{job}/download" if run and run.artifact_ready else None,
    }


@router.get("/jobs/{job}/download")
async def download(job: str, request: Request, account=Depends(buyer)):
    state = request.app.state
    await state.marketplace.job(account[0], job)
    return await download_model_weights(job, state.store, state.orchestrator)


async def dispatch_one(state):
    jobs = await state.marketplace.queued()
    if not jobs:
        return
    job, payload, order = jobs[0]
    try:
        if not await state.store.get_run(job):
            plan = state.orchestrator.planner
            body = TrainingRequest.model_validate_json(payload)
            session = await plan.start_session(body.session_request())
            session.session_id = job
            session.sample_io_pairs = [
                SampleIOPair(id=str(i), input_text=p.input, output_text=p.output)
                for i, p in enumerate(body.examples[:3], 1)
            ]
            session = await plan.handle_chat(
                session,
                user_message="Use my supplied examples and generate options.",
                confirm_io=True,
            )
            session.selected_option_id = "lean"
            session.delivery_mode = "download"
            session.checkout_id = order
            session.checkout_product_id = state.settings.marketplace_product_id
            session.creem_mode = "marketplace"
            await state.store.save_session(session)
            await state.orchestrator.start_paid_run(
                session_id=job, public_origin=state.settings.public_base_url
            )
        await state.marketplace.finish(job, "submitted")
    except Exception:
        logger.exception("Could not submit Marketplace job %s", job)
        if await state.store.get_run(job):
            await state.marketplace.finish(job, "submitted")
        else:
            await state.marketplace.finish(job, "failed")


if sys.platform == "win32":
    import msvcrt

    def _try_lock(handle) -> bool:
        """Take the lock without waiting; False if another process holds it."""
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True

    def _unlock(handle) -> None:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def _try_lock(handle) -> bool:
        """Take the lock without waiting; False if another process holds it."""
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return True

    def _unlock(handle) -> None:
        fcntl.flock(handle, fcntl.LOCK_UN)


async def dispatch_jobs(state):
    # The SQLite-backed service can have multiple web processes on the same host.
    # An OS lock is released on process exit, so queued submissions survive a restart.
    with await asyncio.to_thread(open, state.marketplace.path + ".marketplace.lock", "a") as lock:
        while True:
            if _try_lock(lock):
                try:
                    await dispatch_one(state)
                except Exception:
                    logger.exception("Marketplace queue unavailable")
                finally:
                    _unlock(lock)
            await asyncio.sleep(1)
