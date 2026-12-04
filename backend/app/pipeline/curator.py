"""Strict real-data-first curation engine: User Seed (>=50 skips Keenable) -> Live Keenable + Live HF -> Last-Resort Synthetic."""

from __future__ import annotations

import asyncio
import csv
import io
import json
import logging
import re
from collections import Counter
from collections.abc import Awaitable, Callable
from itertools import zip_longest
from typing import Any, Literal

from app.clients.huggingface import HuggingFaceClient
from app.clients.keenable import FetchedPage, KeenableClient, SearchResult
from app.clients.llm import LLMOutputError, LLMClient, LLMError
from app.pipeline.prompts import (
    KIMI_REAL_DATA_EXTRACT_SYSTEM,
    KIMI_SYNTHETIC_LAST_RESORT_SYSTEM,
)
from app.schemas import (
    CuratedSource,
    DataProvenance,
    DatasetSample,
    DatasetSummary,
    HFDatasetRef,
    ProgressUpdate,
    SampleIOPair,
    SeedAudit,
    TaskSpec,
)

logger = logging.getLogger(__name__)
ProgressCallback = Callable[[ProgressUpdate], Awaitable[None]]


def parse_seed_dataset(
    raw_text: str | None,
    *,
    fmt: Literal["auto", "jsonl", "json", "csv"] = "auto",
    default_system: str = "You are a helpful domain-specialized Small Language Model.",
) -> tuple[list[DatasetSample], str]:
    """Parse user-supplied seed data in JSONL, OpenAI chat JSONL, JSON array, CSV, or arrow pairs."""
    if not raw_text or not raw_text.strip():
        return [], "none"
    text = raw_text.strip()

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
            asst_msg = (
                json.dumps(raw_asst, ensure_ascii=False)
                if isinstance(raw_asst, (dict, list))
                else str(raw_asst).strip()
            )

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
    return samples, detected


def _valid_sample(sample: DatasetSample, expect_json: bool) -> bool:
    if len(sample.user.strip()) < 4 or not sample.assistant.strip():
        return False
    if not expect_json:
        return True
    try:
        return isinstance(json.loads(sample.assistant), (dict, list))
    except ValueError:
        return False


def _same_json_shape(value: Any, example: Any) -> bool:
    if type(value) is not type(example):
        return False
    if isinstance(example, dict):
        return value.keys() == example.keys() and all(
            _same_json_shape(value[key], expected) for key, expected in example.items()
        )
    if isinstance(example, list) and example:
        return all(any(_same_json_shape(item, expected) for expected in example) for item in value)
    return True


def _confirmed_format(task: TaskSpec, examples: list[SampleIOPair]) -> Callable[[DatasetSample], bool]:
    def structured(text: str) -> Any:
        try:
            return json.loads(text)
        except ValueError:
            return None

    inputs = [structured(pair.input_text) for pair in examples]
    structured_inputs = bool(inputs) and all(isinstance(item, (dict, list)) for item in inputs)
    email_pattern = re.compile(r"^Subject:[^\r\n]+\r?\n\s*\n\s*\S", re.IGNORECASE)
    email_inputs = bool(examples) and all(email_pattern.match(pair.input_text.strip()) for pair in examples)
    outputs = [structured(pair.output_text) for pair in examples] if task.output_format == "json" else []
    if any(not isinstance(item, (dict, list)) for item in outputs):
        raise ValueError("A confirmed JSON output example is invalid. Review the examples before training.")

    def accepts(sample: DatasetSample) -> bool:
        if len(sample.user.strip()) < 4 or not sample.assistant.strip():
            return False
        if email_inputs and not email_pattern.match(sample.user.strip()):
            return False
        if structured_inputs and not any(_same_json_shape(structured(sample.user), item) for item in inputs):
            return False
        if task.output_format == "json":
            result = structured(sample.assistant)
            return any(_same_json_shape(result, item) for item in outputs) if outputs else isinstance(result, dict)
        if task.output_format == "label" and task.target_labels:
            return sample.assistant.strip() in task.target_labels
        return True

    return accepts


def audit_seed_data(
    samples: list[DatasetSample],
    *,
    detected_format: str = "none",
    sufficient_threshold: int = 50,
    expect_json: bool = False,
) -> SeedAudit:
    """Audit user seed data to decide if >= 50 clean, balanced examples allow skipping Keenable."""
    if not samples:
        return SeedAudit(
            total_rows=0,
            clean_rows=0,
            duplicate_rows=0,
            json_valid_pct=100.0,
            is_sufficient=False,
            sufficient_threshold=sufficient_threshold,
            detected_format="none",
            quality_summary="No seed dataset uploaded — will curate real domain data via Keenable + Hugging Face.",
        )

    seen: set[str] = set()
    clean: list[DatasetSample] = []
    dups = 0
    json_ok = 0
    for s in samples:
        key = " ".join(s.user.casefold().split())
        if key in seen:
            dups += 1
            continue
        seen.add(key)
        if _valid_sample(s, expect_json):
            clean.append(s)
            json_ok += 1

    labels = Counter()
    for sample in clean:
        if expect_json:
            obj = json.loads(sample.assistant)
            if not isinstance(obj, dict):
                continue
            for key in ("category", "label", "intent"):
                if isinstance(obj.get(key), str):
                    labels[obj[key]] += 1
                    break
    balanced = not labels or (len(labels) >= 2 and max(labels.values()) <= 0.9 * sum(labels.values()))
    json_pct = round(100 * json_ok / max(1, len(seen)), 1)
    is_sufficient = len(clean) >= sufficient_threshold and balanced
    if is_sufficient:
        summary = (
            f"Uploaded {len(clean)} clean, unique examples ({detected_format}) — meets the "
            f">={sufficient_threshold} threshold! Skipping Keenable curation ($0 data cost, 100% real user data)."
        )
    else:
        summary = (
            f"Uploaded {len(clean)} clean examples ({dups} duplicates removed). "
            f"Enrichment is needed to reach {sufficient_threshold} clean examples with balanced labels."
        )

    return SeedAudit(
        total_rows=len(samples),
        clean_rows=len(clean),
        duplicate_rows=dups,
        json_valid_pct=json_pct,
        is_sufficient=is_sufficient,
        sufficient_threshold=sufficient_threshold,
        detected_format=detected_format,
        quality_summary=summary,
    )


def _split_train_val(samples: list[DatasetSample]) -> list[DatasetSample]:
    """Deduplicate and assign 80% train / 20% held-out val with at least 4 validation samples."""
    deduped: list[DatasetSample] = []
    seen: set[str] = set()
    for s in samples:
        key = " ".join(s.user.casefold().split())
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
        if val_assigned < val_target and (
            idx % step == step - 1 or n - idx <= val_target - val_assigned
        ):
            sample.split = "val"
            val_assigned += 1
        else:
            sample.split = "train"
    return deduped


def _clean_web_text(raw: str) -> str:
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", raw)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"[#*_`>]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _extract_web_passages(
    pages: list[FetchedPage], search_results: list[SearchResult]
) -> list[tuple[str, str]]:
    by_source: dict[str, list[str]] = {}
    for page in pages:
        if not page.ok:
            continue
        candidates = by_source.setdefault(page.url, [])
        for para in re.split(r"\n+|(?<=[.!?])\s+", page.content):
            cleaned = _clean_web_text(para)
            if 50 <= len(cleaned) <= 1200 and not cleaned.startswith("http"):
                candidates.append(cleaned)
            if len(candidates) >= 8:
                break
    for hit in search_results:
        cleaned = _clean_web_text(hit.snippet)
        if len(cleaned) >= 45:
            by_source.setdefault(hit.url, []).append(cleaned)
    passages = [(text, url) for group in zip_longest(*by_source.values())
                for url, text in zip(by_source, group) if text]
    unique = []
    fingerprints = []
    for passage, url in passages:
        words = set(re.findall(r"\w+", passage.casefold()))
        if not words or any(x in passage.casefold() for x in ("cookie policy", "accept all cookies", "all rights reserved")):
            continue
        if any(len(words & old) / len(words | old) >= .9 for old in fingerprints):
            continue
        fingerprints.append(words)
        unique.append((passage, url))
    return unique[:96]


def _build_provenance(
    samples: list[DatasetSample], *, skipped_keenable: bool, note: str
) -> DataProvenance:
    total = max(1, len(samples))
    u = sum(1 for s in samples if s.source == "user_seed")
    k = sum(1 for s in samples if s.source == "keenable_real")
    h = sum(1 for s in samples if s.source == "hf_real")
    syn = sum(1 for s in samples if s.source == "synthetic_fallback")
    return DataProvenance(
        user_seed_count=u,
        keenable_real_count=k,
        hf_real_count=h,
        synthetic_count=syn,
        user_real_pct=round((u / total) * 100.0, 1),
        external_real_pct=round(((k + h) / total) * 100.0, 1),
        synthetic_pct=round((syn / total) * 100.0, 1),
        skipped_keenable=skipped_keenable,
        policy_note=note,
    )


class DataCurator:
    """Strict real-data curator powered by Kimi K3.1 Pro, live Keenable, and live Hugging Face."""

    def __init__(
        self,
        *,
        keenable: KeenableClient,
        hf: HuggingFaceClient,
        llm: LLMClient,
        sufficient_threshold: int = 50,
        min_viable_count: int = 24,
        max_queries: int = 6,
        max_pages: int = 16,
    ) -> None:
        self._keenable = keenable
        self._hf = hf
        self._llm = llm
        self._sufficient_threshold = sufficient_threshold
        self._min_viable_count = min_viable_count
        self._max_queries = max_queries
        self._max_pages = max_pages

    async def curate_strict_real(
        self,
        *,
        task_spec: TaskSpec,
        confirmed_io: list[SampleIOPair],
        seed_data: str | None = None,
        seed_format: Literal["auto", "jsonl", "json", "csv"] = "auto",
        target_samples: int = 60,
        session_id: str | None = None,
        on_progress: ProgressCallback | None = None,
    ) -> tuple[list[DatasetSample], DatasetSummary]:
        async def _emit(pct: float, eta: int, text: str) -> None:
            if on_progress is not None:
                await on_progress(
                    ProgressUpdate(
                        stage="data_curation",
                        status_text=text,
                        progress_pct=pct,
                        eta_seconds=eta,
                    )
                )

        await _emit(8.0, 25, "Auditing uploaded user seed data for quality and balance...")
        seed_samples, detected_fmt = parse_seed_dataset(
            seed_data, fmt=seed_format, default_system=task_spec.system_prompt
        )
        # Re-align seed system prompts to confirmed task_spec
        for s in seed_samples:
            s.system = task_spec.system_prompt

        accepts = _confirmed_format(task_spec, confirmed_io)
        rejected_format = 0

        def verified(sample: DatasetSample) -> bool:
            nonlocal rejected_format
            if accepts(sample):
                return True
            rejected_format += 1
            return False

        seed_samples = [sample for sample in seed_samples if verified(sample)]
        audit = audit_seed_data(
            seed_samples,
            detected_format=detected_fmt,
            sufficient_threshold=self._sufficient_threshold,
            expect_json=task_spec.output_format == "json",
        )

        # Tier 1: User seed data is already sufficient (>= 50 clean rows) -> skip Keenable!
        if audit.is_sufficient:
            combined = _split_train_val(seed_samples)
            prov = _build_provenance(
                combined,
                skipped_keenable=True,
                note=f"100% real user data ({len(combined)} clean rows >= {self._sufficient_threshold}). Keenable & synthetic skipped ($0 data cost).",
            )
            await _emit(100.0, 0, "User seed dataset is sufficient — skipping external curation.")
            return combined, DatasetSummary(
                rejected_rows={"confirmed_format": rejected_format},
                total_samples=len(combined),
                train_count=sum(1 for s in combined if s.split == "train"),
                val_count=sum(1 for s in combined if s.split == "val"),
                provenance=prov,
                preview_samples=combined[:10],
            )

        # Tier 2A: LIVE Keenable Web Search + Fetch & LIVE Hugging Face Dataset Discovery
        await _emit(25.0, 20, "Searching live web sources via Keenable & public Hugging Face datasets...")
        angles = ["worked examples", "frequently asked questions and answers", "edge cases and exceptions"]
        candidates = [*task_spec.search_queries, *(f"{task_spec.title} {angle}" for angle in angles),
                      *(f"{task_spec.domain} {label} examples" for label in task_spec.target_labels)]
        queries = list(dict.fromkeys(q.strip() for q in candidates if q.strip()))[:self._max_queries]
        hf_queries = (task_spec.hf_queries or [task_spec.domain])[:2]

        slots = asyncio.Semaphore(3)
        async def search(query: str) -> list[SearchResult]:
            async with slots:
                return await self._safe_keenable_search(query, session_id=session_id)

        search_tasks = [search(q) for q in queries]
        hf_tasks = [self._hf.search_datasets(q, limit=3) for q in hf_queries]
        gathered = await asyncio.gather(*search_tasks, *hf_tasks)

        search_lists = gathered[: len(search_tasks)]
        hf_lists = gathered[len(search_tasks) :]

        all_search: list[SearchResult] = []
        seen_urls: set[str] = set()
        for lst in search_lists:
            for item in lst:
                if item.url and item.url not in seen_urls:
                    seen_urls.add(item.url)
                    all_search.append(item)

        terms = set(re.findall(r"\w+", task_spec.domain.casefold()))
        all_search.sort(key=lambda hit: len(terms.intersection(re.findall(r"\w+", (hit.title + " " + hit.snippet).casefold()))), reverse=True)

        hf_refs: list[HFDatasetRef] = []
        seen_hf: set[str] = set()
        for lst in hf_lists:
            for ref in lst:
                if ref.dataset_id not in seen_hf:
                    seen_hf.add(ref.dataset_id)
                    hf_refs.append(ref)

        # Fetch top Keenable pages + pull real Hugging Face rows in parallel
        await _emit(50.0, 14, f"Fetching {min(len(all_search), self._max_pages)} Keenable web pages and real HF dataset rows...")
        top_urls = [r.url for r in all_search[: self._max_pages]]
        async def fetch_pages() -> list[FetchedPage]:
            pages = []
            for start in range(0, len(top_urls), 8):
                pages.extend(await self._safe_keenable_fetch(top_urls[start:start + 8], session_id=session_id))
            return pages

        fetch_coro = fetch_pages()
        hf_row_coros = [self._hf.fetch_real_rows(ref.dataset_id, limit=15) for ref in hf_refs[:2]]
        fetched_pages, *hf_row_lists = await asyncio.gather(fetch_coro, *hf_row_coros)

        curated_sources: list[CuratedSource] = []
        fetched_by_url = {p.url: p for p in fetched_pages}
        for res in all_search[:self._max_pages]:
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

        # Collect real HF rows (re-formatted if needed, otherwise kept verbatim)
        hf_samples: list[DatasetSample] = []
        for ds_idx, pairs in enumerate(hf_row_lists):
            ds_ref = hf_refs[ds_idx]
            for row_idx, (u_txt, a_txt) in enumerate(pairs, start=1):
                if task_spec.output_format == "json" and not a_txt.strip().startswith("{"):
                    # Keep real input from HF, wrap real HF label into confirmed JSON structure
                    a_txt = json.dumps(
                        {
                            "category": a_txt[:60],
                            "domain": task_spec.domain,
                            "source_label": a_txt[:80],
                        },
                        ensure_ascii=False,
                    )
                hf_samples.append(
                    DatasetSample(
                        id=f"hf_{ds_idx + 1}_{row_idx:03d}",
                        system=task_spec.system_prompt,
                        user=u_txt,
                        assistant=a_txt,
                        source="hf_real",
                        source_url=ds_ref.url,
                        license=ds_ref.license,
                        split="train",
                    )
                )

        # Tier 2B: Kimi extracts real grounded pairs from fetched Keenable web passages
        await _emit(72.0, 8, "Kimi K3.1 Pro extracting real domain training pairs from Keenable pages...")
        passages = _extract_web_passages(fetched_pages, all_search[:self._max_pages])
        real_combined = _split_train_val([s for s in [*seed_samples, *hf_samples]
                                          if verified(s)])
        seen_inputs = {" ".join(s.user.casefold().split()) for s in real_combined}
        accepted_web = 0
        async def collect_passages(passages: list[tuple[str, str]]) -> None:
            nonlocal accepted_web
            for start in range(0, len(passages), 6):
                remaining = max(target_samples, self._min_viable_count) - len(real_combined)
                if remaining <= 0:
                    break
                rows = await self._extract_web_batch(
                    task_spec=task_spec, confirmed_io=confirmed_io,
                    passages=passages[start:start + 6], limit=min(remaining, 6))
                for row in rows:
                    key = " ".join(row.user.casefold().split())
                    if key in seen_inputs or not verified(row):
                        continue
                    seen_inputs.add(key)
                    accepted_web += 1
                    row.id = f"kn_{accepted_web:03d}"
                    real_combined.append(row)

        await collect_passages(passages)
        fetched_urls = set(top_urls)
        for angle in ("case studies with worked examples", "practical scenarios and answers"):
            if len(real_combined) >= self._min_viable_count or not self._max_pages or not self._max_queries:
                break
            await _emit(80.0, 15, f"Keeping {len(real_combined)} verified examples and looking for more sources…")
            hits = await search(f"{task_spec.domain} {task_spec.title} {angle}")
            batch = []
            for hit in [*all_search, *hits]:
                if hit.url and hit.url not in fetched_urls:
                    batch.append(hit)
                    fetched_urls.add(hit.url)
                    if len(batch) >= self._max_pages:
                        break
            for offset in range(0, len(batch), 8):
                group = batch[offset:offset + 8]
                pages = await self._safe_keenable_fetch([hit.url for hit in group], session_id=session_id)
                fetched_pages.extend(pages)
                by_url = {page.url: page for page in pages}
                for hit in group:
                    page = by_url.get(hit.url)
                    curated_sources.append(CuratedSource(title=hit.title[:120], url=hit.url,
                        snippet=hit.snippet[:260], chars_fetched=page.total_chars if page and page.ok else len(hit.snippet),
                        provider="keenable"))
                await collect_passages(_extract_web_passages(pages, group))
                if len(real_combined) >= self._min_viable_count:
                    break


        # Tier 3: Synthetic LAST RESORT ONLY if total real data < min_viable_count
        synthetic_samples: list[DatasetSample] = []
        if not real_combined:
            raise ValueError("Insufficient real source examples to ground training.")
        shortfall = max(0, self._min_viable_count - len(real_combined))
        if shortfall > 0 and len(real_combined) < min(8, self._min_viable_count):
            await _emit(
                88.0,
                4,
                f"Real data count ({len(real_combined)}) below minimum viable ({self._min_viable_count}); generating {shortfall} last-resort fallback pairs...",
            )
            synthetic_samples = await self._generate_last_resort_synthetic(
                task_spec=task_spec,
                confirmed_io=confirmed_io,
                count=shortfall,
            )

        all_samples = _split_train_val([*real_combined, *synthetic_samples])
        all_samples = [s for s in all_samples if verified(s)]
        # Reserve at least four examples each for training and held-out validation on a reduced dataset.
        if len(all_samples) < min(8, self._min_viable_count):
            raise ValueError(f"Insufficient real source examples after broadening the search ({len(all_samples)} usable). Add more labeled examples to the brief.")
        reduced_note = ""
        if len(all_samples) < self._min_viable_count:
            reduced_note = f" Continuing with {len(all_samples)} verified examples after additional searches; the smaller validation set makes accuracy less certain."
            await _emit(95.0, 0, reduced_note.strip())
        prov = _build_provenance(
            all_samples,
            skipped_keenable=False,
            note=(
                f"Strict real-data hierarchy applied: {sum(1 for s in all_samples if s.source == 'user_seed')} user seed, "
                f"{sum(1 for s in all_samples if s.source == 'keenable_real')} Keenable real web, "
                f"{sum(1 for s in all_samples if s.source == 'hf_real')} Hugging Face real rows, "
                f"{sum(1 for s in all_samples if s.source == 'synthetic_fallback')} last-resort synthetic.{reduced_note}"
            ),
        )
        await _emit(100.0, 0, f"Dataset ready: {len(all_samples)} format-verified examples ({rejected_format} rejected) ({prov.user_real_pct + prov.external_real_pct:.0f}% real data).")

        return all_samples, DatasetSummary(
            rejected_rows={"confirmed_format": rejected_format, "duplicate_seed": audit.duplicate_rows, "invalid_seed": audit.total_rows - audit.clean_rows - audit.duplicate_rows},
            source_failures=[page.url for page in fetched_pages if not page.ok],
            total_samples=len(all_samples),
            train_count=sum(1 for s in all_samples if s.split == "train"),
            val_count=sum(1 for s in all_samples if s.split == "val"),
            provenance=prov,
            keenable_sources=curated_sources,
            hf_datasets=hf_refs[:4],
            preview_samples=all_samples[:10],
        )

    async def _safe_keenable_search(
        self, query: str, *, session_id: str | None
    ) -> list[SearchResult]:
        try:
            return await self._keenable.search(
                query, max_results=8, snippet_max_length=1200, session_id=session_id
            )
        except Exception as exc:
            logger.warning("Keenable search skipped for %r: %s", query, exc)
            return []

    async def _safe_keenable_fetch(
        self, urls: list[str], *, session_id: str | None
    ) -> list[FetchedPage]:
        if not urls:
            return []
        try:
            return await self._keenable.fetch(urls, max_chars=12000, session_id=session_id)
        except Exception as exc:
            logger.warning("Keenable fetch skipped: %s", exc)
            return [FetchedPage(url=url, title="", content="", error_code="batch_failed") for url in urls]

    async def _extract_web_batch(
        self, *, task_spec: TaskSpec, confirmed_io: list[SampleIOPair],
        passages: list[tuple[str, str]], limit: int,
    ) -> list[DatasetSample]:
        """Retry malformed responses on progressively smaller groups of source passages."""
        try:
            return await self._extract_real_keenable_pairs(
                task_spec=task_spec, confirmed_io=confirmed_io, passages=passages, limit=limit)
        except LLMOutputError:
            logger.warning("Invalid Kimi extraction for %d passages", len(passages))
            if len(passages) <= 1:
                return []
        middle = len(passages) // 2
        rows = []
        for group in (passages[:middle], passages[middle:]):
            remaining = limit - len(rows)
            if remaining > 0:
                rows.extend(await self._extract_web_batch(
                    task_spec=task_spec, confirmed_io=confirmed_io, passages=group,
                    limit=min(remaining, len(group))))
        return rows

    async def _extract_real_keenable_pairs(
        self,
        *,
        task_spec: TaskSpec,
        confirmed_io: list[SampleIOPair],
        passages: list[tuple[str, str]],
        limit: int,
    ) -> list[DatasetSample]:
        if not passages:
            return []

        extracted: list[DatasetSample] = []
        if self._llm.resolve_provider() != "heuristic":
            try:
                io_ref = [
                    {"input": p.input_text, "output": p.output_text}
                    for p in confirmed_io[:3]
                ]
                passage_block = "\n".join(
                    f"- [{url}] {txt}" for txt, url in passages[:16]
                )
                prompt = (
                    f"Task: {task_spec.title} ({task_spec.domain}, format={task_spec.output_format})\n"
                    f"System Prompt: {task_spec.system_prompt}\n"
                    f"User-Confirmed Sample Input -> Output Format:\n{json.dumps(io_ref, ensure_ascii=False)}\n\n"
                    f"Fetched REAL Keenable Web Passages:\n{passage_block}\n\n"
                    f"Extract up to {limit} real training pairs grounded directly in these passages. Match the confirmed input layout (including email subject and body when shown), output keys, and value types."
                )
                resp = await self._llm.complete_json(
                    system_prompt=KIMI_REAL_DATA_EXTRACT_SYSTEM,
                    user_prompt=prompt,
                    tier="fast",
                    max_tokens=4096,
                    reasoning_effort="none",
                )
                for idx, item in enumerate(resp.get("pairs") or [], start=1):
                    if not isinstance(item, dict):
                        continue
                    u = item.get("user")
                    if isinstance(u, (dict, list)):
                        u = json.dumps(u, ensure_ascii=False)
                    if not isinstance(u, str):
                        continue
                    a = item.get("assistant")
                    a_str = json.dumps(a, ensure_ascii=False) if isinstance(a, (dict, list)) else str(a or "").strip()
                    src = str(item.get("source_url") or "")
                    quote = " ".join(str(item.get("evidence") or "").split())
                    if u and a_str and quote and any(url == src and quote in text for text, url in passages):
                        extracted.append(
                            DatasetSample(
                                id=f"kn_{idx:03d}",
                                system=task_spec.system_prompt,
                                user=u,
                                assistant=a_str,
                                source="keenable_real",
                                source_url=src,
                                source_excerpt=quote,
                                split="train",
                            )
                        )
            except LLMOutputError:
                raise
            except LLMError as exc:
                logger.info("Kimi Keenable extraction fallback: %s", exc)

        return extracted[:limit]

    async def _generate_last_resort_synthetic(
        self,
        *,
        task_spec: TaskSpec,
        confirmed_io: list[SampleIOPair],
        count: int,
    ) -> list[DatasetSample]:
        samples: list[DatasetSample] = []
        if self._llm.resolve_provider() != "heuristic":
            try:
                io_ref = [
                    {"input": p.input_text, "output": p.output_text}
                    for p in confirmed_io[:3]
                ]
                prompt = (
                    f"Task: {task_spec.title} ({task_spec.domain}, output={task_spec.output_format})\n"
                    f"Confirmed Format:\n{json.dumps(io_ref, ensure_ascii=False)}\n"
                    f"Generate exactly {count} minimal last-resort training examples."
                )
                resp = await self._llm.complete_json(
                    system_prompt=KIMI_SYNTHETIC_LAST_RESORT_SYSTEM,
                    user_prompt=prompt,
                    tier="fast",
                    max_tokens=3072,
                )
                for idx, item in enumerate(resp.get("pairs") or [], start=1):
                    if not isinstance(item, dict):
                        continue
                    u = item.get("user")
                    if isinstance(u, (dict, list)):
                        u = json.dumps(u, ensure_ascii=False)
                    if not isinstance(u, str):
                        continue
                    a = item.get("assistant")
                    a_str = json.dumps(a, ensure_ascii=False) if isinstance(a, (dict, list)) else str(a or "").strip()
                    if u and a_str:
                        samples.append(
                            DatasetSample(
                                id=f"syn_{idx:03d}",
                                system=task_spec.system_prompt,
                                user=u,
                                assistant=a_str,
                                source="synthetic_fallback",
                                split="train",
                            )
                        )
            except LLMError as exc:
                logger.info("Last-resort synthetic LLM fallback: %s", exc)

        labels = task_spec.target_labels or ["primary", "secondary", "urgent"]
        while len(samples) < count:
            idx = len(samples) + 1
            lbl = labels[idx % len(labels)]
            u_txt = f"{task_spec.domain} edge-case inquiry #{idx} requiring {lbl} handling."
            a_txt = (
                json.dumps({"category": lbl, "domain": task_spec.domain, "priority": "normal"}, ensure_ascii=False)
                if task_spec.output_format == "json"
                else f"Handled under {lbl} policy for {task_spec.domain}."
            )
            samples.append(
                DatasetSample(
                    id=f"syn_{idx:03d}",
                    system=task_spec.system_prompt,
                    user=u_txt,
                    assistant=a_txt,
                    source="synthetic_fallback",
                    split="train",
                )
            )
        return samples[:count]
