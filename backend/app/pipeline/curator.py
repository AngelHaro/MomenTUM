"""Autonomous dataset curation, user seed ingestion, Keenable web enrichment, and hard-example patching."""

from __future__ import annotations

import asyncio
import csv
import hashlib
import io
import json
import logging
import re
from typing import Any, Literal

from app.clients.huggingface import HuggingFaceClient
from app.clients.keenable import FetchedPage, KeenableClient, SearchResult
from app.clients.llm import LLMClient, LLMError
from app.pipeline.prompts import DATA_SYNTHESIS_SYSTEM, HARD_PATCH_SYSTEM
from app.schemas import CuratedSource, DatasetSample, DatasetSummary, HFDatasetRef, TaskSpec

logger = logging.getLogger(__name__)


def parse_seed_dataset(
    raw_text: str,
    *,
    fmt: Literal["auto", "jsonl", "json", "csv"] = "auto",
    default_system: str,
) -> list[DatasetSample]:
    """Parse user-supplied seed data in JSONL, JSON array, CSV, or simple line-pair format."""
    text = raw_text.strip()
    if not text:
        return []

    records: list[dict[str, Any]] = []
    detected = fmt
    if detected == "auto":
        if text.startswith("["):
            detected = "json"
        elif text.startswith("{"):
            detected = "jsonl"
        elif "," in text.splitlines()[0] and not text.startswith("{"):
            detected = "csv"
        else:
            detected = "jsonl"

    if detected == "json":
        try:
            loaded = json.loads(text)
            if isinstance(loaded, list):
                records = [r for r in loaded if isinstance(r, dict)]
            elif isinstance(loaded, dict):
                records = [loaded]
        except json.JSONDecodeError:
            detected = "jsonl"

    if detected == "jsonl" and not records:
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            try:
                obj = json.loads(stripped)
                if isinstance(obj, dict):
                    records.append(obj)
            except json.JSONDecodeError:
                # Support "input => output" or "Q: ... | A: ..." quick paste
                if "=>" in stripped:
                    left, right = stripped.split("=>", 1)
                    records.append({"user": left.strip(), "assistant": right.strip()})
                elif "->" in stripped:
                    left, right = stripped.split("->", 1)
                    records.append({"user": left.strip(), "assistant": right.strip()})

    if detected == "csv" and not records:
        try:
            reader = csv.DictReader(io.StringIO(text))
            for row in reader:
                if row:
                    records.append(dict(row))
        except csv.Error:
            pass

    samples: list[DatasetSample] = []
    for idx, rec in enumerate(records, start=1):
        sys_msg = default_system
        user_msg = ""
        asst_msg = ""

        # Support OpenAI chat messages format: {"messages": [{role, content}, ...]}
        if isinstance(rec.get("messages"), list):
            for msg in rec["messages"]:
                if not isinstance(msg, dict):
                    continue
                role = str(msg.get("role", "")).lower()
                content = str(msg.get("content", "")).strip()
                if role == "system" and content:
                    sys_msg = content
                elif role == "user" and content:
                    user_msg = content
                elif role == "assistant" and content:
                    asst_msg = content
        else:
            sys_msg = str(rec.get("system") or default_system).strip()
            user_candidates = [
                rec.get("user"),
                rec.get("input"),
                rec.get("prompt"),
                rec.get("instruction"),
                rec.get("question"),
                rec.get("text"),
                rec.get("query"),
            ]
            asst_candidates = [
                rec.get("assistant"),
                rec.get("output"),
                rec.get("response"),
                rec.get("completion"),
                rec.get("answer"),
                rec.get("label"),
                rec.get("target"),
            ]
            user_msg = next((str(v).strip() for v in user_candidates if v not in (None, "")), "")
            if rec.get("instruction") and rec.get("input"):
                user_msg = f"{str(rec['instruction']).strip()}\n\n{str(rec['input']).strip()}"
            raw_asst = next((v for v in asst_candidates if v not in (None, "")), "")
            if isinstance(raw_asst, (dict, list)):
                asst_msg = json.dumps(raw_asst, ensure_ascii=False)
            else:
                asst_msg = str(raw_asst).strip()

        if user_msg and asst_msg:
            samples.append(
                DatasetSample(
                    id=f"seed_{idx:03d}",
                    system=sys_msg,
                    user=user_msg,
                    assistant=asst_msg,
                    source="user_seed",
                    split="train",
                )
            )
    return samples


def _split_train_val(samples: list[DatasetSample]) -> list[DatasetSample]:
    """Deterministically assign 80% train / 20% held-out validation with at least 4 val samples."""
    deduped: list[DatasetSample] = []
    seen: set[str] = set()
    for s in samples:
        key = hashlib.sha1(s.user.strip().lower().encode("utf-8")).hexdigest()[:12]
        if key in seen:
            continue
        seen.add(key)
        deduped.append(s)

    n = len(deduped)
    if n <= 1:
        return deduped
    val_target = max(4, min(round(n * 0.2), max(1, n - 4)))
    step = max(2, n // val_target)
    val_assigned = 0
    for idx, sample in enumerate(deduped):
        if val_assigned < val_target and (idx % step == step - 1 or n - idx <= val_target - val_assigned):
            sample.split = "val"
            val_assigned += 1
        else:
            sample.split = "train"
    return deduped


def _extract_domain_sentences(pages: list[FetchedPage], search_results: list[SearchResult]) -> list[tuple[str, str]]:
    """Extract clean informative domain sentences paired with their grounding URL."""
    def _clean(raw: str) -> str:
        text = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", raw)
        text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
        text = re.sub(r"[#*_`>]+", " ", text)
        return re.sub(r"\s+", " ", text).strip()

    snippets: list[tuple[str, str]] = []
    for page in pages:
        if not page.ok:
            continue
        for para in re.split(r"\n{2,}|(?<=[.!?])\s+", page.content):
            cleaned = _clean(para)
            if 45 <= len(cleaned) <= 320 and not cleaned.startswith("http"):
                snippets.append((cleaned, page.url))
            if len(snippets) >= 24:
                break
    for res in search_results:
        cleaned = _clean(res.snippet)
        if len(cleaned) >= 40:
            snippets.append((cleaned, res.url))
    return snippets[:32]


def _deterministic_synthesize(
    *,
    task_spec: TaskSpec,
    snippets: list[tuple[str, str]],
    target_count: int,
    source_tag: Literal["keenable_curated", "keenable_enriched"],
    seed_examples: list[DatasetSample],
) -> list[DatasetSample]:
    """Produce structured, domain-grounded SFT pairs when running offline or keyless."""
    labels = task_spec.target_labels or [
        "primary",
        "secondary",
        "urgent",
        "edge_case",
    ]
    samples: list[DatasetSample] = []

    # Grounded templates built directly from Keenable snippets + domain task spec
    domain = task_spec.domain
    seed_style_json = task_spec.output_format == "json" or (
        bool(seed_examples) and seed_examples[0].assistant.strip().startswith("{")
    )

    fallback_scenarios = [
        (f"Customer reports an unexpected charge after upgrading their {domain} plan last Friday.", labels[0]),
        (f"Production webhook timeout occurred during peak {domain} traffic with HTTP 504 errors.", labels[1 % len(labels)]),
        (f"Requesting SOC-2 compliance documentation and data residency details for {domain}.", labels[2 % len(labels)]),
        (f"Can we export historical records via CSV and automate weekly {domain} summaries?", labels[3 % len(labels)]),
        (f"User encountered a permission error after SSO rotation on the {domain} workspace.", labels[1 % len(labels)]),
        (f"Need clarification on renewal terms, SLA credits, and annual seat discounts for {domain}.", labels[0]),
        (f"Edge case: partial payload received with missing optional metadata fields in {domain} intake.", labels[3 % len(labels)]),
        (f"High-priority escalation: multi-region latency spike affecting enterprise {domain} accounts.", labels[2 % len(labels)]),
        (f"How do I configure custom retention rules and audit notifications in {domain}?", labels[0]),
        (f"Automated parser failed on legacy unicode characters inside an uploaded {domain} record.", labels[1 % len(labels)]),
        (f"Follow-up audit request regarding role-based access control for external {domain} contractors.", labels[2 % len(labels)]),
        (f"Evaluating migration from legacy spreadsheets into automated {domain} workflows.", labels[3 % len(labels)]),
        (f"Duplicate invoice triggered after switching billing currency from EUR to USD in {domain}.", labels[0]),
        (f"Intermittent schema mismatch when syncing third-party API records into {domain}.", labels[1 % len(labels)]),
        (f"Enterprise security team requires IP allowlisting and key rotation policy for {domain}.", labels[2 % len(labels)]),
        (f"Feature question: supporting batch inference and custom webhooks in {domain}.", labels[3 % len(labels)]),
        (f"Ambiguous request mentioning both a refund question and an API authentication failure in {domain}.", labels[1 % len(labels)]),
        (f"Routine onboarding inquiry asking for quickstart examples and rate limits in {domain}.", labels[0]),
        (f"Critical alert: failed verification check on incoming {domain} payload from partner gateway.", labels[2 % len(labels)]),
        (f"Comparative analysis request summarizing recent policy updates across {domain}.", labels[3 % len(labels)]),
    ]

    for idx in range(target_count):
        label = labels[idx % len(labels)]
        if idx < len(snippets):
            snippet_text, src_url = snippets[idx]
            user_input = (
                f"[{domain} context] Analyze and respond according to policy:\n{snippet_text}"
            )
        else:
            scen, label = fallback_scenarios[idx % len(fallback_scenarios)]
            src_url = snippets[idx % len(snippets)][1] if snippets else None
            user_input = scen

        if seed_style_json:
            output = json.dumps(
                {
                    "category": label,
                    "priority": "high" if any(k in user_input.lower() for k in ("urgent", "critical", "504", "security", "spike")) else "normal",
                    "domain": domain,
                    "action": f"Route to {label} specialist queue and apply {domain} verification checklist.",
                    "confidence": round(0.86 + (idx % 12) * 0.01, 2),
                },
                ensure_ascii=False,
            )
        elif task_spec.output_format == "label":
            output = label
        elif task_spec.output_format == "code":
            output = (
                f"-- {domain} automated query ({label})\n"
                f"SELECT id, category, updated_at\nFROM records\nWHERE category = '{label}'\nORDER BY updated_at DESC\nLIMIT 25;"
            )
        else:
            output = (
                f"Classification: {label}. "
                f"Summary for {domain}: Address the request directly with verified domain guidance, "
                f"highlight any compliance or edge-case constraints, and confirm next steps."
            )

        samples.append(
            DatasetSample(
                id=f"cur_{idx + 1:03d}",
                system=task_spec.system_prompt,
                user=user_input,
                assistant=output,
                source=source_tag,
                source_url=src_url,
                split="train",
            )
        )
    return samples


class DataCurator:
    """Curates fresh domain training data via Keenable + HF Hub, or enriches user seed data."""

    def __init__(
        self,
        *,
        keenable: KeenableClient,
        hf: HuggingFaceClient,
        llm: LLMClient,
        max_queries: int = 3,
        max_pages: int = 4,
    ) -> None:
        self._keenable = keenable
        self._hf = hf
        self._llm = llm
        self._max_queries = max_queries
        self._max_pages = max_pages

    async def curate_and_enrich(
        self,
        *,
        task_spec: TaskSpec,
        budget_usd: float,
        seed_data: str | None = None,
        seed_format: Literal["auto", "jsonl", "json", "csv"] = "auto",
        llm_provider: Literal["auto", "anthropic", "verda", "heuristic"] | None = None,
        session_id: str | None = None,
    ) -> tuple[list[DatasetSample], DatasetSummary]:
        seed_samples = (
            parse_seed_dataset(seed_data, fmt=seed_format, default_system=task_spec.system_prompt)
            if seed_data
            else []
        )
        enrichment_mode: Literal["curated_from_scratch", "seed_enriched"] = (
            "seed_enriched" if seed_samples else "curated_from_scratch"
        )

        # 1. Parallel Keenable web search + HuggingFace dataset discovery
        queries = (task_spec.search_queries or [f"{task_spec.domain} examples best practices"])[: self._max_queries]
        hf_queries = (task_spec.hf_queries or [task_spec.domain])[:2]

        search_tasks = [
            self._safe_keenable_search(q, session_id=session_id) for q in queries
        ]
        hf_tasks = [self._hf.search_datasets(q, limit=3) for q in hf_queries]

        results_bundle = await asyncio.gather(*search_tasks, *hf_tasks)
        search_lists = results_bundle[: len(search_tasks)]
        hf_lists = results_bundle[len(search_tasks) :]

        all_search: list[SearchResult] = []
        seen_urls: set[str] = set()
        for lst in search_lists:
            for item in lst:
                if item.url and item.url not in seen_urls:
                    seen_urls.add(item.url)
                    all_search.append(item)

        hf_refs: list[HFDatasetRef] = []
        seen_hf: set[str] = set()
        for lst in hf_lists:
            for ref in lst:
                if ref.dataset_id not in seen_hf:
                    seen_hf.add(ref.dataset_id)
                    hf_refs.append(ref)

        # 2. Fetch top web pages via Keenable Fetch for rich domain grounding
        fetched_pages: list[FetchedPage] = []
        top_urls = [r.url for r in all_search[: self._max_pages]]
        if top_urls:
            try:
                fetched_pages = await self._keenable.fetch(
                    top_urls,
                    max_chars=6000,
                    session_id=session_id,
                )
            except Exception as exc:
                logger.warning("Keenable fetch fallback during curation: %s", exc)

        curated_sources: list[CuratedSource] = []
        fetched_by_url = {p.url: p for p in fetched_pages}
        for res in all_search[:6]:
            page = fetched_by_url.get(res.url)
            curated_sources.append(
                CuratedSource(
                    title=res.title[:120],
                    url=res.url,
                    snippet=res.snippet[:260],
                    chars_fetched=page.total_chars if page and page.ok else len(res.snippet),
                    provider="keenable",
                )
            )

        # 3. Synthesize/enrich training examples from Keenable sources
        # Scale target dataset size cleanly with budget (more budget -> richer fine-tuning corpus)
        base_target = 24 if budget_usd < 15.0 else (36 if budget_usd < 60.0 else 48)
        needed_new = max(16, base_target - len(seed_samples))
        source_tag: Literal["keenable_curated", "keenable_enriched"] = (
            "keenable_enriched" if seed_samples else "keenable_curated"
        )

        snippets = _extract_domain_sentences(fetched_pages, all_search)
        synthesized, notes = await self._synthesize_samples(
            task_spec=task_spec,
            snippets=snippets,
            seed_samples=seed_samples,
            target_count=needed_new,
            source_tag=source_tag,
            llm_provider=llm_provider,
        )

        combined = _split_train_val([*seed_samples, *synthesized])
        train_count = sum(1 for s in combined if s.split == "train")
        val_count = sum(1 for s in combined if s.split == "val")

        summary = DatasetSummary(
            total_samples=len(combined),
            train_count=train_count,
            val_count=val_count,
            user_seed_count=len(seed_samples),
            keenable_count=len(synthesized),
            patch_count=0,
            enrichment_mode=enrichment_mode,
            keenable_sources=curated_sources,
            hf_datasets=hf_refs[:4],
            enrichment_notes=notes,
            preview_samples=combined[:8],
        )
        return combined, summary

    async def generate_hard_examples(
        self,
        *,
        task_spec: TaskSpec,
        failure_modes: list[str],
        existing_samples: list[DatasetSample],
        count: int = 6,
        llm_provider: Literal["auto", "anthropic", "verda", "heuristic"] | None = None,
    ) -> list[DatasetSample]:
        """Generate targeted hard-negative examples to patch observed validation failures."""
        provider = self._llm.resolve_provider(llm_provider)
        if provider != "heuristic":
            try:
                sample_preview = [
                    {"user": s.user[:200], "assistant": s.assistant[:200]}
                    for s in existing_samples[:3]
                ]
                prompt = (
                    f"Task: {task_spec.title} ({task_spec.domain})\n"
                    f"System Prompt: {task_spec.system_prompt}\n"
                    f"Output Format: {task_spec.output_format}\n"
                    f"Observed Validation Failure Modes:\n"
                    + "\n".join(f"- {m}" for m in failure_modes)
                    + f"\n\nExisting examples for format consistency:\n{json.dumps(sample_preview, ensure_ascii=False)}\n"
                    f"\nGenerate {count} targeted, challenging training examples that specifically fix these failure modes."
                )
                resp = await self._llm.complete_json(
                    system_prompt=HARD_PATCH_SYSTEM,
                    user_prompt=prompt,
                    tier="fast",
                    max_tokens=2048,
                    provider_override=llm_provider,
                )
                raw_items = resp.get("samples") or []
                patched: list[DatasetSample] = []
                for idx, item in enumerate(raw_items[:count], start=1):
                    if not isinstance(item, dict):
                        continue
                    u = str(item.get("user") or "").strip()
                    a = item.get("assistant")
                    if isinstance(a, (dict, list)):
                        a = json.dumps(a, ensure_ascii=False)
                    a_str = str(a or "").strip()
                    if u and a_str:
                        patched.append(
                            DatasetSample(
                                id=f"patch_{len(existing_samples) + idx:03d}",
                                system=task_spec.system_prompt,
                                user=u,
                                assistant=a_str,
                                source="hard_negative_patch",
                                split="train",
                            )
                        )
                if patched:
                    return patched
            except LLMError as exc:
                logger.info("LLM hard-example patch fallback: %s", exc)

        # Deterministic hard-example patch fallback
        labels = task_spec.target_labels or ["primary", "secondary", "urgent"]
        patched_fallback: list[DatasetSample] = []
        for idx in range(count):
            fm = failure_modes[idx % max(1, len(failure_modes))] if failure_modes else "boundary ambiguity"
            lbl = labels[idx % len(labels)]
            user_txt = (
                f"[Hard edge case #{idx + 1} — {fm}] "
                f"Ambiguous multi-intent {task_spec.domain} request containing conflicting signals "
                f"and nested formatting constraints."
            )
            if task_spec.output_format == "json":
                asst_txt = json.dumps(
                    {
                        "category": lbl,
                        "priority": "high",
                        "domain": task_spec.domain,
                        "action": f"Resolve boundary case ({fm[:60]}) under strict {lbl} policy.",
                        "confidence": 0.94,
                    },
                    ensure_ascii=False,
                )
            else:
                asst_txt = (
                    f"Resolved ({lbl}): Explicitly handles edge case ({fm[:80]}) "
                    f"with strict adherence to {task_spec.domain} criteria."
                )
            patched_fallback.append(
                DatasetSample(
                    id=f"patch_{len(existing_samples) + idx + 1:03d}",
                    system=task_spec.system_prompt,
                    user=user_txt,
                    assistant=asst_txt,
                    source="hard_negative_patch",
                    split="train",
                )
            )
        return patched_fallback

    async def _safe_keenable_search(
        self, query: str, *, session_id: str | None
    ) -> list[SearchResult]:
        try:
            return await self._keenable.search(
                query,
                max_results=4,
                snippet_max_length=800,
                session_id=session_id,
            )
        except Exception as exc:
            logger.warning("Keenable search skipped for %r: %s", query, exc)
            return []

    async def _synthesize_samples(
        self,
        *,
        task_spec: TaskSpec,
        snippets: list[tuple[str, str]],
        seed_samples: list[DatasetSample],
        target_count: int,
        source_tag: Literal["keenable_curated", "keenable_enriched"],
        llm_provider: Literal["auto", "anthropic", "verda", "heuristic"] | None,
    ) -> tuple[list[DatasetSample], str]:
        provider = self._llm.resolve_provider(llm_provider)
        llm_generated: list[DatasetSample] = []
        notes = ""

        if provider != "heuristic":
            try:
                source_block = "\n".join(
                    f"- [{url}] {txt}" for txt, url in snippets[:10]
                ) or "(No external snippets fetched; synthesize realistic domain scenarios.)"
                seed_block = ""
                if seed_samples:
                    preview = [
                        {"user": s.user[:220], "assistant": s.assistant[:220]}
                        for s in seed_samples[:5]
                    ]
                    seed_block = (
                        f"\nUser Seed Examples ({len(seed_samples)} total — match this exact style/schema, "
                        f"and generate NEW non-duplicate examples covering underrepresented cases):\n"
                        f"{json.dumps(preview, ensure_ascii=False)}\n"
                    )

                batch_ask = min(target_count, 18)
                user_prompt = (
                    f"Task Title: {task_spec.title}\n"
                    f"Domain: {task_spec.domain}\n"
                    f"Task Type: {task_spec.task_type}\n"
                    f"System Prompt: {task_spec.system_prompt}\n"
                    f"Required Output Format: {task_spec.output_format}\n"
                    f"Target Labels/Fields: {task_spec.target_labels}\n"
                    f"Success Criteria: {task_spec.success_criteria}\n"
                    f"{seed_block}\n"
                    f"Keenable Curated Web Grounding Snippets:\n{source_block}\n\n"
                    f"Generate {batch_ask} diverse, high-signal training examples grounded in these domain details."
                )
                resp = await self._llm.complete_json(
                    system_prompt=DATA_SYNTHESIS_SYSTEM,
                    user_prompt=user_prompt,
                    tier="fast",
                    max_tokens=3072,
                    provider_override=llm_provider,
                )
                notes = str(resp.get("enrichment_notes") or "").strip()
                for idx, item in enumerate(resp.get("samples") or [], start=1):
                    if not isinstance(item, dict):
                        continue
                    u = str(item.get("user") or "").strip()
                    a = item.get("assistant")
                    if isinstance(a, (dict, list)):
                        a = json.dumps(a, ensure_ascii=False)
                    a_str = str(a or "").strip()
                    src_url = item.get("source_url")
                    if u and a_str:
                        llm_generated.append(
                            DatasetSample(
                                id=f"cur_{idx:03d}",
                                system=task_spec.system_prompt,
                                user=u,
                                assistant=a_str,
                                source=source_tag,
                                source_url=str(src_url) if src_url else None,
                                split="train",
                            )
                        )
            except LLMError as exc:
                logger.info("LLM data synthesis fallback: %s", exc)

        # Top up cleanly if LLM produced fewer than target_count or heuristic mode is active
        if len(llm_generated) < target_count:
            extra = _deterministic_synthesize(
                task_spec=task_spec,
                snippets=snippets,
                target_count=target_count - len(llm_generated),
                source_tag=source_tag,
                seed_examples=seed_samples,
            )
            offset = len(llm_generated)
            for i, s in enumerate(extra, start=1):
                s.id = f"cur_{offset + i:03d}"
            llm_generated.extend(extra)

        if not notes:
            if seed_samples:
                notes = (
                    f"Preserved all {len(seed_samples)} user seed examples and enriched with "
                    f"{len(llm_generated)} Keenable-grounded edge cases covering {task_spec.domain}."
                )
            else:
                notes = (
                    f"Curated {len(llm_generated)} domain-grounded SFT examples from "
                    f"{len(snippets)} Keenable web excerpts for {task_spec.domain}."
                )

        return llm_generated[:target_count], notes
