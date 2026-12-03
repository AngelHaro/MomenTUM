"""Lightweight async Hugging Face Hub dataset discovery client."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from app.schemas import HFDatasetRef

logger = logging.getLogger(__name__)


class HuggingFaceClient:
    """Queries public Hugging Face Hub dataset metadata to enrich fine-tuning curation."""

    def __init__(self, http_client: httpx.AsyncClient | None = None, token: str = "") -> None:
        self._owns_client = http_client is None
        self._http = http_client or httpx.AsyncClient(
            timeout=httpx.Timeout(10.0, connect=5.0),
            follow_redirects=True,
        )
        self._token = token

    async def aclose(self) -> None:
        if self._owns_client:
            await self._http.aclose()

    async def search_datasets(self, query: str, *, limit: int = 4) -> list[HFDatasetRef]:
        """Search public Hugging Face datasets by keyword (non-fatal on failure)."""
        cleaned = query.strip()
        if not cleaned:
            return []
        headers: dict[str, str] = {"Accept": "application/json"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        params: dict[str, Any] = {
            "search": cleaned,
            "sort": "downloads",
            "direction": "-1",
            "limit": max(1, min(limit, 10)),
        }
        try:
            resp = await self._http.get(
                "https://huggingface.co/api/datasets",
                params=params,
                headers=headers,
            )
            if resp.status_code != 200:
                return []
            items = resp.json()
            if not isinstance(items, list):
                return []
        except Exception as exc:
            logger.debug("HF dataset lookup skipped for %r: %s", cleaned, exc)
            return []

        refs: list[HFDatasetRef] = []
        for item in items[:limit]:
            ds_id = str(item.get("id") or "").strip()
            if not ds_id:
                continue
            raw_tags = item.get("tags") or []
            clean_tags = [str(t) for t in raw_tags if isinstance(t, str) and not t.startswith("region:")][:5]
            refs.append(
                HFDatasetRef(
                    dataset_id=ds_id,
                    downloads=int(item.get("downloads") or 0),
                    likes=int(item.get("likes") or 0),
                    tags=clean_tags,
                    url=f"https://huggingface.co/datasets/{ds_id}",
                )
            )
        return refs
