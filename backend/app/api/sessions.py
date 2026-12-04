"""Step 1 API: Hybrid Kimi planning sessions, Sample I/O confirmation, 3-option negotiation, and live CREEM checkout."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request

from app.api.deps import get_orchestrator, get_store
from app.clients.creem import CreemError
from app.pipeline.orchestrator import VerdaForgeOrchestrator
from app.schemas import (
    CreateSessionRequest,
    CreateSubscriptionRequest,
    PlanningSession,
    SessionChatRequest,
    SessionCheckoutRequest,
    UpdateSampleIORequest,
)
from app.storage import RunStore

router = APIRouter(prefix="/api/v1/sessions", tags=["sessions"])


def _public_origin(request: Request) -> str:
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
    return f"{proto}://{host}".rstrip("/")


@router.post("", response_model=PlanningSession)
async def create_planning_session(
    payload: CreateSessionRequest,
    orchestrator: VerdaForgeOrchestrator = Depends(get_orchestrator),
) -> PlanningSession:
    """Start a hybrid planning session: Kimi audits seed data, asks clarifying questions, and proposes Sample I/O."""
    return await orchestrator.create_session(payload)


@router.get("", response_model=list[PlanningSession])
async def list_sessions(
    store: RunStore = Depends(get_store),
) -> list[PlanningSession]:
    return await store.list_sessions(limit=25)


@router.get("/{session_id}", response_model=PlanningSession)
async def get_session(
    session_id: str,
    store: RunStore = Depends(get_store),
) -> PlanningSession:
    sess = await store.get_session(session_id)
    if sess is None:
        raise HTTPException(status_code=404, detail=f"Session {session_id!r} not found.")
    if sess.delivery_mode != "hosted" and sess.subscription_status in {"canceled", "expired"} and await store.has_hosting_period(session_id):
        # A cancellation leaves the already paid billing period usable.
        sess.subscription_status = "active"
    return sess


@router.post("/{session_id}/chat", response_model=PlanningSession)
async def chat_planning_session(
    session_id: str,
    payload: SessionChatRequest,
    orchestrator: VerdaForgeOrchestrator = Depends(get_orchestrator),
) -> PlanningSession:
    """Converse with Kimi to refine Sample I/O pairs, confirm format, or negotiate the 3 priced options."""
    try:
        return await orchestrator.chat_session(
            session_id,
            message=payload.message,
            confirm_io=payload.confirm_io,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{session_id}/confirm-io", response_model=PlanningSession)
async def confirm_sample_io(
    session_id: str,
    orchestrator: VerdaForgeOrchestrator = Depends(get_orchestrator),
) -> PlanningSession:
    """Confirm the proposed Sample Input -> Output format and generate the 3 fixed-price Verda options."""
    try:
        return await orchestrator.chat_session(
            session_id,
            message="Confirmed — the sample Input -> Output format looks great. Please generate my 3 priced Verda fine-tuning options.",
            confirm_io=True,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{session_id}/sample-io", response_model=PlanningSession)
async def update_sample_io(
    session_id: str,
    payload: UpdateSampleIORequest,
    orchestrator: VerdaForgeOrchestrator = Depends(get_orchestrator),
) -> PlanningSession:
    """Save sample Input -> Output pairs edited directly by the user."""
    try:
        return await orchestrator.update_sample_io(
            session_id, [(p.input_text, p.output_text) for p in payload.pairs]
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/{session_id}/checkout", response_model=PlanningSession)
async def create_creem_checkout_for_option(
    session_id: str,
    payload: SessionCheckoutRequest,
    request: Request,
    orchestrator: VerdaForgeOrchestrator = Depends(get_orchestrator),
) -> PlanningSession:
    """Create a LIVE CREEM Checkout session (with Boat/Verda/Us split) for the selected fixed-price option."""
    try:
        return await orchestrator.create_session_checkout(
            session_id=session_id,
            option_id=payload.option_id,
            public_origin=_public_origin(request),
            customer_email=payload.customer_email,
            use_test_sandbox=payload.use_test_sandbox,
            delivery_mode=payload.delivery_mode,
            include_monthly_subscription=payload.include_monthly_subscription,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except CreemError as exc:
        raise HTTPException(status_code=exc.status_code or 502, detail=str(exc)) from exc


@router.get("/{session_id}/checkout/status", response_model=PlanningSession)
async def check_creem_checkout_status(
    session_id: str,
    orchestrator: VerdaForgeOrchestrator = Depends(get_orchestrator),
) -> PlanningSession:
    """Verify live CREEM checkout payment status and unlock Verda training once paid."""
    try:
        return await orchestrator.verify_checkout_and_mark_paid(session_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except CreemError as exc:
        raise HTTPException(status_code=exc.status_code or 502, detail=str(exc)) from exc


@router.post("/{session_id}/subscribe", response_model=PlanningSession)
async def create_monthly_subscription_checkout(
    session_id: str,
    payload: CreateSubscriptionRequest,
    request: Request,
    orchestrator: VerdaForgeOrchestrator = Depends(get_orchestrator),
) -> PlanningSession:
    """Create a recurring monthly CREEM subscription checkout (auto-split across Verda, Boat, and VerdaForge)."""
    try:
        return await orchestrator.create_session_subscription_checkout(
            session_id=session_id,
            public_origin=_public_origin(request),
            option_id=payload.option_id,
            customer_email=payload.customer_email,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except CreemError as exc:
        raise HTTPException(status_code=exc.status_code or 502, detail=str(exc)) from exc


@router.get("/{session_id}/subscribe/status", response_model=PlanningSession)
async def check_monthly_subscription_status(
    session_id: str,
    orchestrator: VerdaForgeOrchestrator = Depends(get_orchestrator),
) -> PlanningSession:
    """Verify live CREEM monthly recurring subscription status."""
    try:
        return await orchestrator.verify_subscription_and_mark_active(session_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except CreemError as exc:
        raise HTTPException(status_code=exc.status_code or 502, detail=str(exc)) from exc


@router.post("/{session_id}/sandbox-confirm", response_model=PlanningSession)
async def confirm_test_sandbox_payment(
    session_id: str,
    kind: str = "training",
    store: RunStore = Depends(get_store),
    orchestrator: VerdaForgeOrchestrator = Depends(get_orchestrator),
) -> PlanningSession:
    """Simulate checkout.completed strictly for test_sandbox checkouts during interactive UI testing."""
    session = await store.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail=f"Session {session_id!r} not found.")
    mode = session.subscription_creem_mode if kind == "subscription" else session.creem_mode
    if mode != "test_sandbox":
        raise HTTPException(
            status_code=403,
            detail="Sandbox confirmation is only permitted when creem_mode is 'test_sandbox'.",
        )
    try:
        if kind == "subscription":
            return await orchestrator.verify_subscription_and_mark_active(session_id)
        return await orchestrator.verify_checkout_and_mark_paid(session_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except CreemError as exc:
        raise HTTPException(status_code=exc.status_code or 502, detail=str(exc)) from exc
