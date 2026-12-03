#!/usr/bin/env python3
"""Quick CLI smoke test against a running LiveVerify backend or direct pipeline."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from app.clients.creem import CreemClient
from app.clients.keenable import KeenableClient
from app.clients.llm import LLMClient
from app.config import get_settings
from app.pipeline.report import render_markdown_report
from app.pipeline.verifier import LiveVerifyPipeline
from app.schemas import VerifyPageRequest
from app.storage import ReportStore


async def run_local(url: str, max_claims: int, history: bool, markdown: bool) -> None:
    settings = get_settings()
    keenable = KeenableClient(settings)
    llm = LLMClient(settings)
    creem = CreemClient(settings)
    store = ReportStore(settings.database_path)
    await store.init()

    pipeline = LiveVerifyPipeline(
        settings=settings,
        keenable=keenable,
        llm=llm,
        creem=creem,
        store=store,
    )
    try:
        req = VerifyPageRequest(
            url=url,
            max_claims=max_claims,
            check_history=history,
        )
        final_report = None
        async for event_name, payload in pipeline.verify_page_stream(req):
            if event_name == "report_complete":
                final_report = payload
            else:
                print(f"[{event_name}] {json.dumps(payload, default=str)[:220]}", file=sys.stderr)

        if final_report is None:
            print("Pipeline did not produce a report.", file=sys.stderr)
            sys.exit(1)

        if markdown:
            from app.schemas import VerificationReport

            print(render_markdown_report(VerificationReport.model_validate(final_report)))
        else:
            print(json.dumps(final_report, indent=2, default=str))
    finally:
        await keenable.aclose()
        await llm.aclose()
        await creem.aclose()


def main() -> None:
    parser = argparse.ArgumentParser(description="Run a live LiveVerify check on any URL.")
    parser.add_argument("url", help="Target webpage URL to verify")
    parser.add_argument("--max-claims", type=int, default=6)
    parser.add_argument("--no-history", action="store_true")
    parser.add_argument("--markdown", action="store_true", help="Print Markdown report instead of JSON")
    args = parser.parse_args()
    asyncio.run(run_local(args.url, args.max_claims, not args.no_history, args.markdown))


if __name__ == "__main__":
    main()
