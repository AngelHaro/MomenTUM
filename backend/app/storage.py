"""Async SQLite persistence for LiveVerify verification reports."""

from __future__ import annotations

import os
from pathlib import Path

import aiosqlite

from app.schemas import OverallStatus, ReportListItem, VerificationReport


class ReportStore:
    """Lightweight async SQLite repository for storing and retrieving reports."""

    def __init__(self, db_path: str) -> None:
        self._db_path = db_path
        self._initialized = False

    async def init(self) -> None:
        if self._initialized:
            return
        if self._db_path != ":memory:":
            parent = Path(self._db_path).parent
            if str(parent) and str(parent) != ".":
                os.makedirs(parent, exist_ok=True)
        async with aiosqlite.connect(self._db_path) as db:
            # Handle seamless migration if an older schema (with trust_score) exists
            async with db.execute("PRAGMA table_info(reports)") as cur:
                cols = {row[1] for row in await cur.fetchall()}
            if cols and "overall_status" not in cols:
                await db.execute("DROP TABLE reports")

            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS reports (
                    report_id TEXT PRIMARY KEY,
                    url TEXT NOT NULL,
                    domain TEXT NOT NULL,
                    page_title TEXT NOT NULL,
                    checked_at TEXT NOT NULL,
                    overall_status TEXT NOT NULL,
                    status_headline TEXT NOT NULL,
                    claim_count INTEGER NOT NULL,
                    flagged_count INTEGER NOT NULL,
                    executive_summary TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                )
                """
            )
            await db.execute(
                "CREATE INDEX IF NOT EXISTS idx_reports_checked_at ON reports (checked_at DESC)"
            )
            await db.execute(
                "CREATE INDEX IF NOT EXISTS idx_reports_domain ON reports (domain)"
            )
            await db.commit()
        self._initialized = True

    async def save(self, report: VerificationReport) -> None:
        await self.init()
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                """
                INSERT OR REPLACE INTO reports (
                    report_id, url, domain, page_title, checked_at,
                    overall_status, status_headline, claim_count, flagged_count,
                    executive_summary, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    report.report_id,
                    report.url,
                    report.domain,
                    report.page_title,
                    report.checked_at.isoformat(),
                    report.overall_status.value,
                    report.status_headline,
                    len(report.claims),
                    report.flagged_count,
                    report.executive_summary,
                    report.model_dump_json(),
                ),
            )
            await db.commit()

    async def get(self, report_id: str) -> VerificationReport | None:
        await self.init()
        async with (
            aiosqlite.connect(self._db_path) as db,
            db.execute(
                "SELECT payload_json FROM reports WHERE report_id = ?", (report_id,)
            ) as cursor,
        ):
            row = await cursor.fetchone()
            if not row:
                return None
            return VerificationReport.model_validate_json(row[0])

    async def list_recent(
        self,
        *,
        limit: int = 20,
        offset: int = 0,
        domain: str | None = None,
    ) -> list[ReportListItem]:
        await self.init()
        query = (
            "SELECT report_id, url, domain, page_title, checked_at, "
            "overall_status, status_headline, claim_count, flagged_count, executive_summary "
            "FROM reports"
        )
        params: list[object] = []
        if domain:
            query += " WHERE domain = ?"
            params.append(domain.lower())
        query += " ORDER BY checked_at DESC LIMIT ? OFFSET ?"
        params.extend([limit, offset])

        async with aiosqlite.connect(self._db_path) as db, db.execute(query, params) as cursor:
            rows = await cursor.fetchall()

        return [
            ReportListItem(
                report_id=row[0],
                url=row[1],
                domain=row[2],
                page_title=row[3],
                checked_at=row[4],
                overall_status=OverallStatus(row[5]),
                status_headline=row[6],
                claim_count=row[7],
                flagged_count=row[8],
                executive_summary=row[9],
            )
            for row in rows
        ]

    async def delete(self, report_id: str) -> bool:
        await self.init()
        async with aiosqlite.connect(self._db_path) as db:
            cursor = await db.execute("DELETE FROM reports WHERE report_id = ?", (report_id,))
            await db.commit()
            return cursor.rowcount > 0
