"""Async Hugging Face Hub dataset discovery and real row fetcher (Datasets Server API)."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from typing import Any

import httpx

from momentum.schemas import HFDatasetRef

logger = logging.getLogger(__name__)


class HuggingFaceClient:
    """Discovers public Hugging Face datasets and pulls real labeled rows to avoid synthetic data."""

    def __init__(self, http_client: httpx.AsyncClient | None = None, token: str = "") -> None:
        self._owns_client = http_client is None
        self._http = http_client or httpx.AsyncClient(
            timeout=httpx.Timeout(12.0, connect=6.0),
            follow_redirects=True,
        )
        self._token = token
        self._requests = asyncio.Semaphore(4)
        self._cache: dict[str, tuple[float, httpx.Response]] = {}

    async def aclose(self) -> None:
        if self._owns_client:
            await self._http.aclose()

    def _headers(self) -> dict[str, str]:
        headers: dict[str, str] = {"Accept": "application/json"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        return headers

    async def _get(self, url: str, *, params: dict) -> httpx.Response:
        key = str(httpx.URL(url, params=params))
        entry = self._cache.get(key)
        if entry and time.monotonic() < entry[0]:
            return entry[1]
        async with self._requests:
            response = await self._http.get(url, params=params, headers=self._headers())
        directives = {
            item.strip().lower() for item in response.headers.get("cache-control", "").split(",")
        }
        ttl = next((int(item[8:]) for item in directives if re.fullmatch(r"max-age=\d+", item)), 0)
        if (
            not self._token
            and response.status_code == 200
            and "public" in directives
            and not directives.intersection({"no-store", "no-cache", "private"})
            and ttl > 0
        ):
            if len(self._cache) >= 64:
                self._cache.pop(next(iter(self._cache)))
            self._cache[key] = (time.monotonic() + min(ttl, 300), response)
        return response

    async def search_datasets(self, query: str, *, limit: int = 4) -> list[HFDatasetRef]:
        cleaned = query.strip()
        if not cleaned:
            return []
        params: dict[str, Any] = {
            "search": cleaned,
            "sort": "downloads",
            "direction": "-1",
            "limit": max(1, min(limit, 10)),
        }
        resp = await self._get(
            "https://huggingface.co/api/datasets",
            params=params,
        )
        resp.raise_for_status()
        items = resp.json()
        if not isinstance(items, list):
            return []

        refs: list[HFDatasetRef] = []
        for item in items[:limit]:
            ds_id = str(item.get("id") or "").strip()
            if not ds_id:
                continue
            raw_tags = item.get("tags") or []
            clean_tags = [
                str(t) for t in raw_tags if isinstance(t, str) and not t.startswith("region:")
            ][:5]
            refs.append(
                HFDatasetRef(
                    dataset_id=ds_id,
                    license=next(
                        (
                            tag[8:]
                            for tag in raw_tags
                            if isinstance(tag, str) and tag.startswith("license:")
                        ),
                        None,
                    ),
                    downloads=int(item.get("downloads") or 0),
                    likes=int(item.get("likes") or 0),
                    tags=clean_tags,
                    url=f"https://huggingface.co/datasets/{ds_id}",
                )
            )
        return refs

    async def fetch_real_rows(self, dataset_id: str, *, limit: int = 20) -> list[tuple[str, str]]:
        """Pull real (input, output) pairs from Hugging Face Datasets Server API."""
        try:
            splits_resp = await self._get(
                "https://datasets-server.huggingface.co/splits",
                params={"dataset": dataset_id},
            )
            if splits_resp.status_code != 200:
                return []
            splits = splits_resp.json().get("splits") or []
            if not splits:
                return []
            chosen = next((s for s in splits if s.get("split") == "train"), splits[0])
            config = chosen.get("config", "default")
            split = chosen.get("split", "train")

            rows_resp = await self._get(
                "https://datasets-server.huggingface.co/rows",
                params={
                    "dataset": dataset_id,
                    "config": config,
                    "split": split,
                    "offset": 0,
                    "length": max(1, min(limit, 50)),
                },
            )
            if rows_resp.status_code != 200:
                return []
            rows_data = rows_resp.json().get("rows") or []
        except Exception as exc:
            logger.debug("HF real row fetch skipped for %s: %s", dataset_id, exc)
            return []

        pairs: list[tuple[str, str]] = []
        input_keys = (
            "instruction",
            "input",
            "prompt",
            "question",
            "text",
            "query",
            "utterance",
            "user",
            "context",
        )
        output_keys = (
            "output",
            "response",
            "answer",
            "completion",
            "assistant",
            "label",
            "category",
            "intent",
            "sql",
            "target",
        )

        for wrapper in rows_data:
            row = wrapper.get("row") if isinstance(wrapper, dict) else None
            if not isinstance(row, dict):
                continue
            if isinstance(row.get("messages"), list):
                u = next(
                    (
                        str(m.get("content", "")).strip()
                        for m in row["messages"]
                        if isinstance(m, dict) and m.get("role") == "user"
                    ),
                    "",
                )
                a = next(
                    (
                        str(m.get("content", "")).strip()
                        for m in row["messages"]
                        if isinstance(m, dict) and m.get("role") == "assistant"
                    ),
                    "",
                )
                if u and a:
                    pairs.append((u[:1200], a[:1200]))
                continue

            u_val = next((row[k] for k in input_keys if row.get(k) not in (None, "")), None)
            a_val = next((row[k] for k in output_keys if row.get(k) not in (None, "")), None)
            if u_val is None or a_val is None:
                continue
            u_str = (
                json.dumps(u_val, ensure_ascii=False)
                if isinstance(u_val, (dict, list))
                else str(u_val).strip()
            )
            a_str = (
                json.dumps(a_val, ensure_ascii=False)
                if isinstance(a_val, (dict, list))
                else str(a_val).strip()
            )
            if len(u_str) >= 12 and len(a_str) >= 1:
                pairs.append((u_str[:1200], a_str[:1200]))
        return pairs
