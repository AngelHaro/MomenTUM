"""Kimi K3.1 Pro conversational planning agent: clarifying questions, Sample I/O confirmation, and 3 priced options."""

from __future__ import annotations

import json
import logging
import re
import uuid
from typing import Any, Literal

from app.clients.llm import LLMClient, LLMError
from app.clients.verda_cloud import (
    SLM_BY_ID,
    VERDA_GPU_CATALOG,
    VerdaCloudClient,
    VerdaCloudError,
    recommend_serving_gpu,
)
from app.config import Settings
from app.pipeline.curator import audit_seed_data, parse_seed_dataset
from app.pipeline.pricing import compute_fixed_pricing
from app.pipeline.prompts import KIMI_CHAT_NEGOTIATE_SYSTEM, KIMI_INTERVIEW_SYSTEM
from app.schemas import (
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
        ttype: Literal["classification", "extraction", "qa", "code", "summarization", "instruction", "domain_chat"] = "code"
        ofmt: Literal["json", "text", "label", "markdown", "code"] = "code"
        domain = "Code & SQL Generation"
        labels = ["select_query", "aggregation", "filter_report"]
    elif any(k in low for k in ("classif", "triage", "categor", "ticket", "route")):
        ttype = "classification"
        ofmt = "json" if usage.request_shape == "structured_json" or "json" in low else "label"
        domain = "Support & Triage Operations"
        labels = ["billing", "technical_bug", "security", "feature_request"]
    elif any(k in low for k in ("extract", "parse", "medical", "symptom", "nda", "contract", "invoice")):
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
        "fine", "tune", "finetune", "slm", "llm", "model", "language", "small",
        "fast", "that", "for", "with", "into", "from", "and", "the", "build", "create",
    }
    words = [w for w in re.findall(r"[A-Za-z0-9]+", prompt) if len(w) > 2 and w.lower() not in stop][:5]
    title = (" ".join(words).title() + " SLM")[:52] if words else f"{domain} SLM"
    slug = _slugify(" ".join(words[:4]) if words else domain)
    sys_prompt = (
        f"You are a fine-tuned Small Language Model specialized in {domain}. "
        + (
            "Respond ONLY with a compact valid JSON object matching the confirmed schema."
            if ofmt == "json"
            else "Respond concisely and accurately according to domain policy."
        )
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
    """Build 3 Verda-grounded priced options (Lean, Balanced, Max Accuracy) with guaranteed positive margin."""
    keenable_cost = 0.0 if seed_audit.is_sufficient else 0.65
    data_str_skip = f"Use your {seed_audit.clean_rows} clean seed examples only (skip Keenable · $0 data cost)"
    data_str_enrich = (
        f"Preserve your {seed_audit.clean_rows} seed rows + curate real Keenable web & Hugging Face examples"
        if seed_audit.clean_rows > 0
        else "Curate real domain examples from Keenable Search/Fetch + public Hugging Face datasets"
    )
    data_strategy = data_str_skip if seed_audit.is_sufficient else data_str_enrich

    # Default calibrated proposals grounded in live FIN-01 Verda GPUs
    defaults = [
        {
            "option_id": "lean",
            "label": "Lean & Ultra-Fast",
            "recommended": False,
            "model_id": "Qwen/Qwen2.5-0.5B-Instruct"
            if task_spec.task_type == "classification"
            else "Qwen/Qwen2.5-1.5B-Instruct",
            "training_gpu": "A100_40GB",
            "use_spot_for_pilot": True,
            "serving_gpu": "L40S",
            "pilot_runs": 0,
            "estimated_gpu_hours": 0.35,
            "estimated_duration_minutes": 14,
            "expected_accuracy_range": "82% – 88%",
            "tradeoffs": "Lowest cost & fastest inference (<180ms); skips exploration pilot and may miss subtle multi-step reasoning.",
            "lora_r": 16,
            "learning_rate": 2e-4,
            "epochs": 3,
        },
        {
            "option_id": "balanced",
            "label": "Balanced · Recommended",
            "recommended": True,
            "model_id": "Qwen/Qwen2.5-1.5B-Instruct"
            if budget_usd < 18.0
            else "Qwen/Qwen2.5-3B-Instruct",
            "training_gpu": "A100_40GB",
            "use_spot_for_pilot": True,
            "serving_gpu": "L40S",
            "pilot_runs": 1,
            "estimated_gpu_hours": 0.75,
            "estimated_duration_minutes": 26,
            "expected_accuracy_range": "88% – 93%",
            "tradeoffs": "Best accuracy-per-dollar: runs a quick Verda Spot pilot + full QLoRA run with Kimi early-stopping supervision.",
            "lora_r": 32,
            "learning_rate": 1.5e-4,
            "epochs": 3,
        },
        {
            "option_id": "max_accuracy",
            "label": "High-Accuracy Pro",
            "recommended": False,
            "model_id": "Qwen/Qwen2.5-3B-Instruct"
            if budget_usd < 25.0
            else "Qwen/Qwen2.5-7B-Instruct",
            "training_gpu": "A100_80GB",
            "use_spot_for_pilot": True,
            "serving_gpu": "L40S",
            "pilot_runs": 1,
            "estimated_gpu_hours": 1.35,
            "estimated_duration_minutes": 42,
            "expected_accuracy_range": "92% – 96%",
            "tradeoffs": "Highest reasoning & edge-case fidelity on Verda A100 80GB; higher training time and slightly slower inference latency.",
            "lora_r": 32,
            "learning_rate": 1e-4,
            "epochs": 4,
        },
    ]

    # Merge any valid Kimi-proposed overrides while enforcing real Verda GPU & SLM catalogs
    prop_by_id: dict[str, dict[str, Any]] = {}
    for raw in kimi_proposals or []:
        if isinstance(raw, dict) and raw.get("option_id") in {"lean", "balanced", "max_accuracy"}:
            prop_by_id[raw["option_id"]] = raw

    options: list[PlanOption] = []
    for base in defaults:
        oid: Literal["lean", "balanced", "max_accuracy"] = base["option_id"]  # type: ignore[assignment]
        ov = prop_by_id.get(oid, {})

        model_id = str(ov.get("model_id") or base["model_id"])
        if model_id not in SLM_BY_ID:
            model_id = str(base["model_id"])
        slm = SLM_BY_ID[model_id]
        # Avoid gated Llama models if HF_TOKEN is not configured
        if slm.gated and not settings.hf_token:
            model_id = str(base["model_id"])
            slm = SLM_BY_ID[model_id]

        gpu_code = str(ov.get("training_gpu") or base["training_gpu"])
        if gpu_code not in VERDA_GPU_CATALOG:
            gpu_code = str(base["training_gpu"])
        gpu = VERDA_GPU_CATALOG[gpu_code]

        use_spot = bool(ov.get("use_spot_for_pilot", base["use_spot_for_pilot"]))
        est_hours = float(ov.get("estimated_gpu_hours") or base["estimated_gpu_hours"])
        est_hours = max(0.20, min(est_hours, 8.0))
        blended_rate = (gpu.spot_hourly_usd * 0.4 + gpu.hourly_usd * 0.6) if use_spot else gpu.hourly_usd
        verda_training_usd = round(max(0.60, est_hours * blended_rate), 2)

        # Keep Lean and Balanced comfortably inside user's max training budget when possible
        target_cap = budget_usd * (0.60 if oid == "lean" else (0.95 if oid == "balanced" else 1.35))
        # Reverse-calculate max COGS that stays under target_cap after 35% margin + CREEM fee
        max_verda_for_cap = max(0.60, (target_cap * 0.94 - 0.40) / (1.0 + settings.platform_margin_pct) - keenable_cost - 0.25)
        if oid in {"lean", "balanced"} and verda_training_usd > max_verda_for_cap:
            verda_training_usd = round(max(0.60, max_verda_for_cap), 2)

        kimi_cost = round(0.15 if oid == "lean" else (0.28 if oid == "balanced" else 0.45), 2)
        serving_gpu_code = str(ov.get("serving_gpu") or recommend_serving_gpu(slm.params_b).code)
        if serving_gpu_code not in VERDA_GPU_CATALOG:
            serving_gpu_code = "L40S"

        pricing = compute_fixed_pricing(
            verda_training_usd=verda_training_usd,
            keenable_data_usd=keenable_cost,
            kimi_agent_usd=kimi_cost,
            usage=usage,
            model_id=model_id,
            serving_gpu_code=serving_gpu_code,
            settings=settings,
        )

        lora_r = int(ov.get("lora_r") or base["lora_r"])
        lr = float(ov.get("learning_rate") or base["learning_rate"])
        epochs = int(ov.get("epochs") or base["epochs"])

        options.append(
            PlanOption(
                option_id=oid,
                label=str(ov.get("label") or base["label"]),
                recommended=bool(ov.get("recommended", base["recommended"])),
                model_id=model_id,
                model_params_b=slm.params_b,
                training_gpu=gpu.code,
                training_gpu_instance_type=gpu.instance_type,
                use_spot_for_pilot=use_spot,
                serving_gpu=serving_gpu_code,
                pilot_runs=int(ov.get("pilot_runs", base["pilot_runs"])),
                estimated_duration_minutes=int(ov.get("estimated_duration_minutes") or base["estimated_duration_minutes"]),
                data_strategy=str(ov.get("data_strategy") or data_strategy),
                expected_accuracy_range=str(ov.get("expected_accuracy_range") or base["expected_accuracy_range"]),
                tradeoffs=str(ov.get("tradeoffs") or base["tradeoffs"]),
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
        if not self._verda.configured:
            return f"Region {location_code}: A100_40GB, A100_80GB, L40S, V100, H100."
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
        except VerdaCloudError:
            return f"Region {location_code}: standard Verda GPU catalog."

    async def start_session(self, req: CreateSessionRequest) -> PlanningSession:
        session_id = f"sess_{uuid.uuid4().hex[:10]}"
        seed_samples, detected_fmt = parse_seed_dataset(req.seed_data, fmt=req.seed_data_format)
        seed_audit = audit_seed_data(
            seed_samples,
            detected_format=detected_fmt,
            sufficient_threshold=self._settings.user_seed_sufficient_count,
            expect_json=req.usage.request_shape == "structured_json",
        )
        verda_ctx = await self._fetch_live_verda_context(req.location_code)

        task_spec = _fallback_task_spec(req.prompt, req.usage)
        sample_io = _fallback_sample_io(task_spec)
        clarifying_questions = [
            f"Are there specific edge cases or strict refusal/fallback labels we must enforce for {task_spec.domain}?",
            f"With ~{req.usage.requests_per_day:,} req/day and a {req.usage.latency_target_ms}ms latency target, do you prefer ultra-low latency (0.5B–1.5B) or maximum reasoning accuracy (3B–7B)?",
        ]
        assistant_msg = (
            f"I've analyzed your request for **{task_spec.title}** (budget cap **${req.budget_usd:.2f}**, "
            f"~{req.usage.requests_per_day:,} req/day). {seed_audit.quality_summary}\n\n"
            f"Before I price out your 3 Verda fine-tuning options, please review the **3 proposed Sample Input → Output pairs** "
            f"below and let me know if anything about the fields, tone, or edge cases should change — or click **Confirm Sample I/O Format** to generate your 3 options."
        )

        if self._llm.resolve_provider() != "heuristic":
            try:
                seed_preview = [
                    {"user": s.user[:220], "assistant": s.assistant[:220]}
                    for s in seed_samples[:4]
                ]
                user_prompt = (
                    f"User SLM Use Case:\n{req.prompt}\n\n"
                    f"Max Training Budget: ${req.budget_usd:.2f} USD\n"
                    f"Usage Profile: {req.usage.model_dump_json()}\n"
                    f"Seed Dataset Audit: {seed_audit.model_dump_json()}\n"
                    f"Seed Preview: {json.dumps(seed_preview, ensure_ascii=False)}\n"
                    f"{verda_ctx}\n\n"
                    f"Ask 2-3 crisp clarifying questions and generate 3 concrete Sample Input -> Output pairs for confirmation."
                )
                raw = await self._llm.complete_json(
                    system_prompt=KIMI_INTERVIEW_SYSTEM,
                    user_prompt=user_prompt,
                    tier="fast",
                    max_tokens=3200,
                )
                task_spec = self._parse_task_spec(raw.get("task_spec"), fallback=task_spec)
                parsed_io = self._parse_sample_io(raw.get("sample_io_pairs"))
                if parsed_io:
                    sample_io = parsed_io
                if raw.get("clarifying_questions"):
                    clarifying_questions = [str(q) for q in raw["clarifying_questions"] if q][:3]
                if raw.get("assistant_message"):
                    assistant_msg = str(raw["assistant_message"]).strip()
            except LLMError as exc:
                logger.warning("Kimi start_session fallback: %s", exc)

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
            for phrase in ("looks good", "confirm", "approved", "show options", "give me the 3 options", "generate options", "yes proceed")
        )
        should_confirm = session.io_confirmed or explicit_confirm

        kimi_proposals: list[dict[str, Any]] | None = None
        assistant_reply = ""

        if self._llm.resolve_provider() != "heuristic":
            try:
                history_txt = "\n".join(
                    f"{m.role.upper()}: {m.content}" for m in session.messages[-8:]
                )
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
                session.task_spec = self._parse_task_spec(raw.get("task_spec"), fallback=session.task_spec)
                parsed_io = self._parse_sample_io(raw.get("sample_io_pairs"))
                if parsed_io:
                    session.sample_io_pairs = parsed_io
                if raw.get("io_confirmed") is True or should_confirm:
                    should_confirm = True
                if isinstance(raw.get("option_proposals"), list):
                    kimi_proposals = raw["option_proposals"]
                assistant_reply = str(raw.get("assistant_message") or "").strip()
            except LLMError as exc:
                logger.warning("Kimi chat negotiation fallback: %s", exc)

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
            if not assistant_reply:
                assistant_reply = (
                    "Sample Input → Output format locked in! I've configured **3 Verda fine-tuning options** below "
                    "(each with fixed upfront pricing covering Verda compute, data curation, 35% platform margin, and CREEM fees — zero surprise charges). "
                    "Select an option to pay via CREEM & launch training, or ask me to adjust any constraint."
                )
        else:
            session.status = "awaiting_io_confirmation"
            if not assistant_reply:
                assistant_reply = (
                    "Got it — I've noted your feedback and updated the proposed Sample Input → Output examples below. "
                    "Click **Confirm Sample I/O Format** whenever they look right so I can generate your 3 priced options."
                )

        session.messages.append(ChatTurn(role="assistant", content=assistant_reply))
        session.updated_at = utc_now_iso()
        return session

    @staticmethod
    def _parse_task_spec(raw: Any, *, fallback: TaskSpec) -> TaskSpec:
        if not isinstance(raw, dict):
            return fallback
        valid_types = {"classification", "extraction", "qa", "code", "summarization", "instruction", "domain_chat"}
        valid_fmts = {"json", "text", "label", "markdown", "code"}
        return TaskSpec(
            title=str(raw.get("title") or fallback.title)[:60],
            slug=_slugify(str(raw.get("slug") or raw.get("title") or fallback.slug)),
            task_type=raw.get("task_type") if raw.get("task_type") in valid_types else fallback.task_type,
            domain=str(raw.get("domain") or fallback.domain)[:80],
            system_prompt=str(raw.get("system_prompt") or fallback.system_prompt),
            output_format=raw.get("output_format") if raw.get("output_format") in valid_fmts else fallback.output_format,
            eval_metric=str(raw.get("eval_metric") or fallback.eval_metric),
            search_queries=[str(q) for q in (raw.get("search_queries") or fallback.search_queries) if q][:3],
            hf_queries=[str(q) for q in (raw.get("hf_queries") or fallback.hf_queries) if q][:2],
            success_criteria=str(raw.get("success_criteria") or fallback.success_criteria),
            target_labels=[str(x) for x in (raw.get("target_labels") or fallback.target_labels) if x][:6],
            target_accuracy=float(raw.get("target_accuracy") or fallback.target_accuracy),
        )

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
            out = json.dumps(out_raw, ensure_ascii=False) if isinstance(out_raw, (dict, list)) else str(out_raw).strip()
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
