"""Offline curation benchmark on identical in-memory source fixtures (no network, no paid calls).

Run from the repository root after ``pip install -e .``: ``python scripts/benchmark_curator.py``.
Without an inference provider the curator keeps only verbatim sources, as in the report.
"""

import asyncio
import json
import statistics
import time
from unittest.mock import AsyncMock

from momentum.clients.keenable import FetchedPage, SearchResult
from momentum.clients.llm import LLMClient
from momentum.config import Settings
from momentum.pipeline.curator import DataCurator
from momentum.pipeline.planner_agent import _fallback_sample_io, _fallback_task_spec
from momentum.schemas import UsageProfile


async def main():
    llm = LLMClient(Settings(llm_provider="heuristic"))
    spec = _fallback_task_spec("Classify support tickets into JSON", UsageProfile())
    try:
        for path, count in (("sufficient", 60), ("sparse", 8), ("noisy", 8)):
            seed = "\n".join(
                json.dumps(
                    {
                        "user": f"Account ticket {i}: verify my invoice",
                        # Same keys and types as the confirmed examples, or the format gate drops it.
                        "assistant": json.dumps(
                            {
                                "category": ["billing", "security"][i % 2],
                                "priority": "normal",
                                "action": "Route ticket",
                                "confidence": 0.9,
                            }
                        ),
                    }
                )
                for i in range(count)
            )
            kn, hf = AsyncMock(), AsyncMock()
            hf.search_datasets.return_value = []
            paragraph = (
                "Payment disputes require the original invoice and a documented customer request."
            )
            repeats = 20 if path == "noisy" else 1
            url = "https://example.invalid/support"
            kn.search.return_value = [SearchResult("Support guide", url, paragraph)] * repeats
            kn.fetch.return_value = [
                FetchedPage(url=url, title="Support", content=(paragraph + "\n\n") * repeats)
            ]
            curator = DataCurator(keenable=kn, hf=hf, llm=llm)
            elapsed = []
            stopped = ""
            for _ in range(5):
                started = time.perf_counter()
                try:
                    rows, summary = await curator.curate_strict_real(
                        task_spec=spec, confirmed_io=_fallback_sample_io(spec), seed_data=seed
                    )
                except ValueError as exc:  # fails closed before any GPU would be allocated
                    rows, summary, stopped = [], None, str(exc)
                elapsed.append(time.perf_counter() - started)
            median = statistics.median(elapsed)
            print(
                json.dumps(
                    {
                        "fixture": path,
                        "median_ms": round(1000 * median, 3),
                        "accepted": len(rows),
                        "rows_per_minute": round(60 * len(rows) / median),
                        "synthetic": summary.provenance.synthetic_count if summary else 0,
                        "stopped": stopped,
                        "duplicates": len(rows) - len({s.user.casefold() for s in rows}),
                        "valid_json": sum(isinstance(json.loads(s.assistant), dict) for s in rows),
                        "search_calls": kn.search.await_count // 5,
                    }
                )
            )
    finally:
        await llm.aclose()


if __name__ == "__main__":
    asyncio.run(main())
