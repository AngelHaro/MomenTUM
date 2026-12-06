"""Reconcile reviewed USD invoice lines from Verda. Operator-only, no customer debit."""

from __future__ import annotations

import argparse
import asyncio
from decimal import Decimal
from pathlib import Path

import aiosqlite
from pydantic import BaseModel, Field

from momentum.storage import RunStore


class InvoiceLine(BaseModel):
    # The identifier must be the provider invoice number plus its stable line ID.
    provider_line_id: str = Field(min_length=1)
    deployment_id: str
    replica_minutes: int = Field(ge=0)
    usd_per_replica_minute: Decimal = Field(ge=0, decimal_places=10)
    invoice_usd: Decimal = Field(ge=0, decimal_places=2)


async def reconcile(db_path: str, line: InvoiceLine) -> bool:
    expected = (line.replica_minutes * line.usd_per_replica_minute).quantize(Decimal("0.01"))
    if expected != line.invoice_usd:
        raise ValueError("Replica minutes and rate do not reconcile to the invoice.")
    async with aiosqlite.connect(db_path) as db:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute(
            "SELECT payload_json FROM hosting_usage WHERE provider_line_id=?",
            (line.provider_line_id,),
        ) as cur:
            previous = await cur.fetchone()
        if previous:
            if InvoiceLine.model_validate_json(previous[0]) != line:
                raise ValueError("Conflicting provider invoice line. Review the correction.")
            return False
        async with db.execute(
            "SELECT 1 FROM deployments WHERE deployment_id=?", (line.deployment_id,)
        ) as cur:
            if not await cur.fetchone():
                raise ValueError("Unknown deployment.")
        await db.execute(
            "INSERT INTO hosting_usage VALUES (?,?,?,?,?)",
            (
                line.provider_line_id,
                line.deployment_id,
                line.replica_minutes,
                int(line.invoice_usd * 100),
                line.model_dump_json(),
            ),
        )
        await db.commit()
        return True


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("reviewed_invoice_lines", type=Path)
    args = parser.parse_args()
    if not args.database.is_file():
        parser.error("Select the existing application database.")
    await RunStore(str(args.database)).init()
    for row in args.reviewed_invoice_lines.read_text(encoding="utf-8").splitlines():
        if row.strip():
            print(
                "recorded"
                if await reconcile(str(args.database), InvoiceLine.model_validate_json(row))
                else "duplicate"
            )


if __name__ == "__main__":
    asyncio.run(main())
