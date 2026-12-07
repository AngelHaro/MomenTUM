"""Planning agent: task specification, three examples and three priced plans from a brief."""

from __future__ import annotations

import json
import logging
import re
import uuid
from typing import Any, Literal

from momentum.clients.llm import LLMClient, LLMError
from momentum.clients.verda_cloud import (
    SLM_BY_ID,
    VERDA_GPU_CATALOG,
    VerdaCloudClient,
    VerdaCloudError,
)
from momentum.config import Settings
from momentum.pipeline.curator import audit_seed_data, parse_seed_dataset
from momentum.pipeline.pricing import compute_fixed_pricing
from momentum.pipeline.prompts import KIMI_CHAT_NEGOTIATE_SYSTEM, KIMI_INTERVIEW_SYSTEM
from momentum.schemas import (
    ChatTurn,
    CreateSessionRequest,
    Hyperparams,
    PlanningSession,
    PlanOption,
    SampleIOPair,
    SeedAudit,
    TaskSpec,
    UsageProfile,
    utc_now_iso,
)

logger = logging.getLogger(__name__)


def _slugify(text: str, *, max_len: int = 32) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return (slug[:max_len].strip("-")) or "custom-slm"


def _fallback_task_spec(prompt: str, usage: UsageProfile) -> TaskSpec:
    low = prompt.lower()
    if any(k in low for k in ("sql", "code", "python", "query")):
        ttype: Literal[
            "classification",
            "extraction",
            "qa",
            "code",
            "summarization",
            "instruction",
            "domain_chat",
        ] = "code"
        ofmt: Literal["json", "text", "label", "markdown", "code"] = "code"
        domain = "Code & SQL Generation"
        labels = ["select_query", "aggregation", "filter_report"]
    elif any(k in low for k in ("classif", "triage", "categor", "ticket", "route")):
        ttype = "classification"
        ofmt = "json" if usage.request_shape == "structured_json" or "json" in low else "label"
        domain = "Support & Triage Operations"
        labels = ["billing", "technical_bug", "security", "feature_request"]
    elif any(
        k in low for k in ("extract", "parse", "medical", "symptom", "nda", "contract", "invoice")
    ):
        ttype = "extraction"
        ofmt = "json"
        domain = "Structured Domain Extraction"
        labels = ["high_risk", "standard", "needs_review"]
    else:
        ttype = "domain_chat"
        ofmt = "json" if usage.request_shape == "structured_json" or "json" in low else "text"
        domain = "Specialized Domain Assistant"
        labels = ["resolved", "escalate", "clarify"]

    stop = {
        "fine",
        "tune",
        "finetune",
        "slm",
        "llm",
        "model",
        "language",
        "small",
        "fast",
        "that",
        "for",
        "with",
        "into",
        "from",
        "and",
        "the",
        "build",
        "create",
    }
    words = [
        w for w in re.findall(r"[A-Za-z0-9]+", prompt) if len(w) > 2 and w.lower() not in stop
    ][:5]
    title = (" ".join(words).title() + " SLM")[:52] if words else f"{domain} SLM"
    slug = _slugify(" ".join(words[:4]) if words else domain)
    sys_prompt = f"You are a fine-tuned Small Language Model specialized in {domain}. " + (
        "Respond ONLY with a compact valid JSON object matching the confirmed schema."
        if ofmt == "json"
        else "Respond concisely and accurately according to domain policy."
    )
    return TaskSpec(
        title=title,
        slug=slug,
        task_type=ttype,
        domain=domain,
        system_prompt=sys_prompt,
        output_format=ofmt,
        eval_metric="json_schema_accuracy" if ofmt == "json" else "accuracy",
        search_queries=[
            f"{domain} real world examples edge cases",
            f"{' '.join(words[:4])} taxonomy guidelines",
            f"{domain} benchmark dataset examples",
        ],
        hf_queries=[domain.lower(), ttype],
        success_criteria=f"Reach >=88% held-out accuracy on {domain} with strict {ofmt} compliance.",
        target_labels=labels,
        target_accuracy=0.88,
    )


def _fallback_sample_io(task_spec: TaskSpec) -> list[SampleIOPair]:
    labels = task_spec.target_labels or ["primary", "secondary", "urgent"]
    samples: list[SampleIOPair] = []
    scenarios = [
        (
            f"Standard {task_spec.domain} request: customer needs immediate help with {labels[0]} workflow.",
            labels[0],
            "Covers core happy-path formatting.",
        ),
        (
            f"Urgent escalation in {task_spec.domain}: unexpected failure affecting production SLA.",
            labels[min(1, len(labels) - 1)],
            "Tests high-priority detection & escalation.",
        ),
        (
            f"Ambiguous edge case combining {labels[0]} and {labels[-1]} requirements in one message.",
            labels[-1],
            "Verifies disambiguation on multi-intent input.",
        ),
    ]
    for idx, (inp, lbl, why) in enumerate(scenarios, start=1):
        if task_spec.output_format == "json":
            out = json.dumps(
                {
                    "category": lbl,
                    "priority": "high" if idx == 2 else "normal",
                    "action": f"Route to {lbl} queue",
                    "confidence": 0.94,
                },
                ensure_ascii=False,
            )
        elif task_spec.output_format == "code":
            out = f"SELECT id, status FROM events WHERE category = '{lbl}' ORDER BY created_at DESC LIMIT 25;"
        else:
            out = f"Category: {lbl}. Recommended action: Handle via standard {task_spec.domain} playbook."
        samples.append(SampleIOPair(id=f"ex_{idx}", input_text=inp, output_text=out, rationale=why))
    return samples


def _build_three_options(
    *,
    task_spec: TaskSpec,
    seed_audit: SeedAudit,
    budget_usd: float,
    usage: UsageProfile,
    settings: Settings,
    kimi_proposals: list[dict[str, Any]] | None = None,
) -> list[PlanOption]:
    """Build 3 Verda-grounded priced options (Lean, Balanced, Max Accuracy) with flat customer prices."""
    keenable_cost = 0.0 if seed_audit.is_sufficient else 0.65
    labels = {"lean": "Small", "balanced": "Medium", "max_accuracy": "Big"}
    if not isinstance(kimi_proposals, list) or len(kimi_proposals) != 3:
        raise LLMError("The planning model must supply three pricing proposals.")
    prop_by_id = {
        p["option_id"]: p for p in kimi_proposals if isinstance(p, dict) and "option_id" in p
    }
    if set(prop_by_id) != set(labels):
        raise LLMError("The planning model returned invalid pricing tiers.")

    options: list[PlanOption] = []
    for oid, label in labels.items():
        ov = prop_by_id[oid]
        required = {
            "model_id",
            "recommended",
            "serving_gpu",
            "lora_r",
            "learning_rate",
            "epochs",
            "use_spot_for_pilot",
            "estimated_gpu_hours",
            "pilot_runs",
            "estimated_duration_minutes",
            "expected_accuracy_range",
            "tradeoffs",
            "data_strategy",
            "target_dataset_examples",
            "max_device_batch_size",
        }
        if not required.issubset(ov) or any(ov[k] is None for k in required):
            raise LLMError(f"The planning model returned an incomplete {oid} proposal.")
        model_id = ov["model_id"]
        if model_id not in SLM_BY_ID:
            raise LLMError(f"Unknown proposed model: {model_id}")
        slm = SLM_BY_ID[model_id]
        # Avoid gated Llama models if HF_TOKEN is not configured
        if slm.gated and not settings.hf_token:
            raise LLMError("The proposed model requires Hugging Face access.")

        gpu = VERDA_GPU_CATALOG["A100_40GB"]
        target_examples = ov.get("target_dataset_examples")
        if type(target_examples) is not int or not 60 <= target_examples <= 120:
            raise LLMError("The planning model proposed an invalid dataset size.")
        batch_ceiling = ov["max_device_batch_size"]
        if batch_ceiling not in (4, 8):
            raise LLMError("The planning model proposed an invalid batch size.")

        use_spot = bool(ov["use_spot_for_pilot"])
        est_hours = float(ov["estimated_gpu_hours"])
        est_hours = max(0.20, min(est_hours, 8.0))
        blended_rate = (
            (gpu.spot_hourly_usd * 0.4 + gpu.hourly_usd * 0.6) if use_spot else gpu.hourly_usd
        )
        verda_training_usd = round(max(0.60, est_hours * blended_rate), 2)

        kimi_cost = round(0.15 if oid == "lean" else (0.28 if oid == "balanced" else 0.45), 2)
        serving_gpu_code = str(ov["serving_gpu"])
        if serving_gpu_code not in VERDA_GPU_CATALOG:
            raise LLMError("Unknown serving GPU in pricing proposal.")

        pricing = compute_fixed_pricing(
            option_id=oid,
            verda_training_usd=verda_training_usd,
            keenable_data_usd=keenable_cost,
            kimi_agent_usd=kimi_cost,
            usage=usage,
            model_id=model_id,
            serving_gpu_code=serving_gpu_code,
            settings=settings,
        )

        lora_r = int(ov["lora_r"])
        lr = float(ov["learning_rate"])
        epochs = int(ov["epochs"])

        options.append(
            PlanOption(
                option_id=oid,
                target_dataset_examples=target_examples,
                max_device_batch_size=batch_ceiling,
                label=label,
                model_id=model_id,
                model_params_b=slm.params_b,
                training_gpu=gpu.code,
                training_gpu_instance_type=gpu.instance_type,
                use_spot_for_pilot=use_spot,
                serving_gpu=serving_gpu_code,
                pilot_runs=int(ov["pilot_runs"]),
                estimated_duration_minutes=int(ov["estimated_duration_minutes"]),
                data_strategy=str(ov["data_strategy"]),
                expected_accuracy_range=str(ov["expected_accuracy_range"]),
                tradeoffs=str(ov["tradeoffs"]),
                pricing=pricing,
                hyperparams=Hyperparams(
                    lora_r=max(8, min(lora_r, 64)),
                    lora_alpha=max(16, min(lora_r * 2, 128)),
                    learning_rate=max(1e-5, min(lr, 5e-4)),
                    epochs=max(1, min(epochs, 6)),
                    eval_steps=10,
                ),
            )
        )
    picks = [oid for oid, proposal in prop_by_id.items() if proposal.get("recommended") is True]
    if len(picks) != 1:
        raise LLMError("The planning model must recommend exactly one tier.")
    selected = picks[0]
    best = next(option for option in options if option.option_id == selected)
    best.recommended = True
    return options


class KimiPlannerAgent:
    """User-facing conversational planning & negotiation agent powered by Kimi K3.1 Pro on Verda."""

    def __init__(
        self,
        *,
        settings: Settings,
        llm: LLMClient,
        verda_cloud: VerdaCloudClient,
    ) -> None:
        self._settings = settings
        self._llm = llm
        self._verda = verda_cloud

    async def _fetch_live_verda_context(self, location_code: str) -> str:
        if self._settings.local_compute:
            return (
                "Training runs on the operator's own machine (local mode), not on Verda. "
                "Propose catalog models as usual; the local worker trains a small stand-in model."
            )
        if not self._verda.configured:
            raise LLMError("Verda inventory credentials are missing.")
        try:
            spot_avail = await self._verda.get_instance_availability(
                location_code=location_code, is_spot=True
            )
            ondemand_avail = await self._verda.get_instance_availability(
                location_code=location_code, is_spot=False
            )
            return (
                f"LIVE Verda {location_code} availability RIGHT NOW — "
                f"On-Demand: {ondemand_avail[:8]} | Spot: {spot_avail[:8]}"
            )
        except VerdaCloudError as exc:
            raise LLMError("Verda inventory lookup failed.") from exc

    async def start_session(self, req: CreateSessionRequest) -> PlanningSession:
        session_id = f"sess_{uuid.uuid4().hex[:10]}"
        seed_samples, detected_fmt = parse_seed_dataset(req.seed_data, fmt=req.seed_data_format)
        seed_audit = audit_seed_data(
            seed_samples,
            detected_format=detected_fmt,
            sufficient_threshold=self._settings.user_seed_sufficient_count,
            expect_json=req.usage.request_shape == "structured_json",
        )
        provider = self._llm.resolve_provider()
        if provider != "verda" and not (
            self._settings.local_compute or self._settings.local_checkout
        ):
            raise LLMError("Verda inference is required to generate the examples.")
        seed_preview = [
            {"user": s.user[:220], "assistant": s.assistant[:220]} for s in seed_samples[:4]
        ]
        user_prompt = (
            f"User SLM Use Case:\n{req.prompt}\n\n"
            f"Max Training Budget: ${req.budget_usd:.2f} USD\n"
            f"Usage Profile: {req.usage.model_dump_json()}\n"
            f"Seed Dataset Audit: {seed_audit.model_dump_json()}\n"
            f"Seed Preview: {json.dumps(seed_preview, ensure_ascii=False)}\n"
            f"Ask 2-3 crisp clarifying questions and generate 3 concrete Sample Input -> Output pairs for confirmation."
        )
        raw = await self._llm.complete_json(
            system_prompt=KIMI_INTERVIEW_SYSTEM,
            user_prompt=user_prompt,
            tier="fast",
            max_tokens=3200,
        )
        task_spec = self._parse_task_spec(raw.get("task_spec"))
        parsed_io = self._parse_sample_io(raw.get("sample_io_pairs"))
        if len(parsed_io) != 3:
            raise LLMError("The planning model did not return three complete sample pairs.")
        sample_io = parsed_io
        clarifying_questions = raw.get("clarifying_questions")
        assistant_msg = raw.get("assistant_message")
        if (
            not isinstance(clarifying_questions, list)
            or not clarifying_questions
            or not assistant_msg
        ):
            raise LLMError("Incomplete intake response from the planning model.")

        return PlanningSession(
            session_id=session_id,
            status="awaiting_io_confirmation",
            request=req,
            task_spec=task_spec,
            seed_audit=seed_audit,
            clarifying_questions=clarifying_questions,
            sample_io_pairs=sample_io,
            io_confirmed=False,
            messages=[
                ChatTurn(role="user", content=req.prompt),
                ChatTurn(role="assistant", content=assistant_msg),
            ],
        )

    async def handle_chat(
        self,
        session: PlanningSession,
        *,
        user_message: str,
        confirm_io: bool = False,
    ) -> PlanningSession:
        session.messages.append(ChatTurn(role="user", content=user_message))
        verda_ctx = await self._fetch_live_verda_context(session.request.location_code)

        # Detect explicit confirmation in user message or button flag
        lower = user_message.lower()
        explicit_confirm = confirm_io or any(
            phrase in lower
            for phrase in (
                "looks good",
                "confirm",
                "approved",
                "show options",
                "give me the 3 options",
                "generate options",
                "yes proceed",
            )
        )
        should_confirm = session.io_confirmed or explicit_confirm

        kimi_proposals: list[dict[str, Any]] | None = None
        assistant_reply = ""

        history_txt = "\n".join(f"{m.role.upper()}: {m.content}" for m in session.messages[-8:])
        prompt = (
            f"Current TaskSpec: {session.task_spec.model_dump_json()}\n"
            f"Current Sample I/O Pairs: {json.dumps([p.model_dump() for p in session.sample_io_pairs], ensure_ascii=False)}\n"
            f"IO Already Confirmed: {should_confirm}\n"
            f"Max Training Budget: ${session.request.budget_usd:.2f}\n"
            f"Usage Profile: {session.request.usage.model_dump_json()}\n"
            f"Seed Audit: {session.seed_audit.model_dump_json()}\n"
            f"{verda_ctx}\n\n"
            f"Conversation so far:\n{history_txt}\n\n"
            f"Respond to the latest user message. If IO is confirmed ({should_confirm}), return `generate_options: true` "
            f"with 3 concrete Verda option_proposals (`lean`, `balanced`, `max_accuracy`)."
        )
        raw = await self._llm.complete_json(
            system_prompt=KIMI_CHAT_NEGOTIATE_SYSTEM,
            user_prompt=prompt,
            tier="strong",
            max_tokens=3600,
        )
        if not should_confirm:
            session.task_spec = self._parse_task_spec(raw.get("task_spec"))
            parsed_io = self._parse_sample_io(raw.get("sample_io_pairs"))
            if len(parsed_io) != 3:
                raise LLMError("The planning model must supply three examples.")
            session.sample_io_pairs = parsed_io
        if raw.get("io_confirmed") is True or should_confirm:
            should_confirm = True
        if isinstance(raw.get("option_proposals"), list):
            kimi_proposals = raw["option_proposals"]
        assistant_reply = str(raw.get("assistant_message") or "").strip()
        if not assistant_reply:
            raise LLMError("The planning model returned no reply.")

        # Allow budget adjustments mentioned in chat (e.g. "under $15")
        budget_match = re.search(r"\$\s*(\d+(?:\.\d{1,2})?)", user_message)
        if budget_match:
            new_b = float(budget_match.group(1))
            if 3.0 <= new_b <= 1000.0:
                session.request.budget_usd = new_b

        session.io_confirmed = should_confirm
        if should_confirm:
            session.options = _build_three_options(
                task_spec=session.task_spec,
                seed_audit=session.seed_audit,
                budget_usd=session.request.budget_usd,
                usage=session.request.usage,
                settings=self._settings,
                kimi_proposals=kimi_proposals,
            )
            session.status = "options_ready"
        else:
            session.status = "awaiting_io_confirmation"
        session.messages.append(ChatTurn(role="assistant", content=assistant_reply))
        session.updated_at = utc_now_iso()
        return session

    @staticmethod
    def _parse_task_spec(raw: Any) -> TaskSpec:
        if not isinstance(raw, dict) or not set(TaskSpec.model_fields).issubset(raw):
            raise LLMError("The planning model returned an incomplete task specification.")
        try:
            return TaskSpec.model_validate(raw)
        except ValueError as exc:
            raise LLMError("The planning model returned an invalid task specification.") from exc

    @staticmethod
    def _parse_sample_io(raw: Any) -> list[SampleIOPair]:
        if not isinstance(raw, list):
            return []
        pairs: list[SampleIOPair] = []
        for idx, item in enumerate(raw[:4], start=1):
            if not isinstance(item, dict):
                continue
            inp = str(item.get("input_text") or item.get("input") or "").strip()
            out_raw = item.get("output_text") or item.get("output") or ""
            out = (
                json.dumps(out_raw, ensure_ascii=False)
                if isinstance(out_raw, (dict, list))
                else str(out_raw).strip()
            )
            if inp and out:
                pairs.append(
                    SampleIOPair(
                        id=str(item.get("id") or f"ex_{idx}"),
                        input_text=inp,
                        output_text=out,
                        rationale=str(item.get("rationale") or ""),
                    )
                )
        return pairs
