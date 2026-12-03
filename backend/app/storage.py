"""Async SQLite persistence for PlanningSessions, FineTuneRuns, VerdaDeployments, and Internal Billing Ledger."""

from __future__ import annotations

from pathlib import Path

import aiosqlite

from app.schemas import (
    BillingLedgerEntry,
    FineTuneRun,
    PlanningSession,
    RunListItem,
    VerdaDeployment,
)


class RunStore:
    """Stores sessions, fine-tuning runs, Verda deployments, and internal P&L billing entries."""

    def __init__(self, db_path: str = "data/verdaforge.db") -> None:
        self._db_path = db_path

    async def init(self) -> None:
        if self._db_path != ":memory:":
            Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    session_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    checkout_id TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                )
                """
            )
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    model_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    fixed_price_usd REAL NOT NULL,
                    accrued_verda_usd REAL NOT NULL,
                    final_accuracy REAL,
                    deployed INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                )
                """
            )
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS deployments (
                    deployment_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    deployment_name TEXT NOT NULL,
                    api_key TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                )
                """
            )
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS billing_ledger (
                    ledger_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    run_id TEXT,
                    creem_checkout_id TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                )
                """
            )
            await db.execute(
                "CREATE INDEX IF NOT EXISTS idx_sessions_created ON sessions (created_at DESC)"
            )
            await db.execute(
                "CREATE INDEX IF NOT EXISTS idx_sessions_checkout ON sessions (checkout_id)"
            )
            await db.execute(
                "CREATE INDEX IF NOT EXISTS idx_runs_created ON runs (created_at DESC)"
            )
            await db.commit()

    # ------------------------------------------------------------------
    # Planning Sessions
    # ------------------------------------------------------------------

    async def save_session(self, session: PlanningSession) -> None:
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                """
                INSERT INTO sessions (session_id, status, checkout_id, created_at, updated_at, payload_json)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    status = excluded.status,
                    checkout_id = excluded.checkout_id,
                    updated_at = excluded.updated_at,
                    payload_json = excluded.payload_json
                """,
                (
                    session.session_id,
                    session.status,
                    session.checkout_id,
                    session.created_at,
                    session.updated_at,
                    session.model_dump_json(),
                ),
            )
            await db.commit()

    async def get_session(self, session_id: str) -> PlanningSession | None:
        async with (
            aiosqlite.connect(self._db_path) as db,
            db.execute("SELECT payload_json FROM sessions WHERE session_id = ?", (session_id,)) as cur,
        ):
            row = await cur.fetchone()
            return PlanningSession.model_validate_json(row[0]) if row else None

    async def get_session_by_checkout(self, checkout_id: str) -> PlanningSession | None:
        async with aiosqlite.connect(self._db_path) as db:
            async with db.execute(
                "SELECT payload_json FROM sessions WHERE checkout_id = ?", (checkout_id,)
            ) as cur:
                row = await cur.fetchone()
                if row:
                    return PlanningSession.model_validate_json(row[0])
            async with db.execute(
                "SELECT payload_json FROM sessions ORDER BY created_at DESC LIMIT 50"
            ) as cur:
                rows = await cur.fetchall()
                for r in rows:
                    sess = PlanningSession.model_validate_json(r[0])
                    if sess.subscription_checkout_id == checkout_id:
                        return sess
        return None

    async def list_sessions(self, *, limit: int = 25) -> list[PlanningSession]:
        async with (
            aiosqlite.connect(self._db_path) as db,
            db.execute(
                "SELECT payload_json FROM sessions ORDER BY created_at DESC LIMIT ?",
                (max(1, min(limit, 100)),),
            ) as cur,
        ):
            rows = await cur.fetchall()
            return [PlanningSession.model_validate_json(r[0]) for r in rows]

    # ------------------------------------------------------------------
    # Fine-Tuning Runs
    # ------------------------------------------------------------------

    async def save_run(self, run: FineTuneRun) -> None:
        deployed = 1 if run.deployment is not None else 0
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                """
                INSERT INTO runs (
                    run_id, session_id, title, model_id, status, fixed_price_usd,
                    accrued_verda_usd, final_accuracy, deployed, created_at, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    status = excluded.status,
                    accrued_verda_usd = excluded.accrued_verda_usd,
                    final_accuracy = excluded.final_accuracy,
                    deployed = excluded.deployed,
                    payload_json = excluded.payload_json
                """,
                (
                    run.run_id,
                    run.session_id,
                    run.task_spec.title,
                    run.selected_option.model_id,
                    run.status,
                    run.selected_option.pricing.fixed_customer_price_usd,
                    run.total_accrued_verda_usd,
                    run.final_accuracy,
                    deployed,
                    run.created_at,
                    run.model_dump_json(),
                ),
            )
            await db.commit()

    async def get_run(self, run_id: str) -> FineTuneRun | None:
        async with (
            aiosqlite.connect(self._db_path) as db,
            db.execute("SELECT payload_json FROM runs WHERE run_id = ?", (run_id,)) as cur,
        ):
            row = await cur.fetchone()
            return FineTuneRun.model_validate_json(row[0]) if row else None

    async def list_runs(self, *, limit: int = 30) -> list[RunListItem]:
        async with (
            aiosqlite.connect(self._db_path) as db,
            db.execute(
                """
                SELECT run_id, session_id, title, model_id, status, fixed_price_usd,
                       accrued_verda_usd, final_accuracy, deployed, created_at
                FROM runs
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (max(1, min(limit, 100)),),
            ) as cur,
        ):
            rows = await cur.fetchall()
            return [
                RunListItem(
                    run_id=r[0],
                    session_id=r[1],
                    title=r[2],
                    model_id=r[3],
                    status=r[4],
                    fixed_price_usd=float(r[5]),
                    accrued_verda_usd=float(r[6]),
                    final_accuracy=float(r[7]) if r[7] is not None else None,
                    deployed=bool(r[8]),
                    created_at=r[9],
                )
                for r in rows
            ]

    async def delete_run(self, run_id: str) -> bool:
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute("DELETE FROM deployments WHERE run_id = ?", (run_id,))
            cur = await db.execute("DELETE FROM runs WHERE run_id = ?", (run_id,))
            await db.commit()
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Verda Deployments
    # ------------------------------------------------------------------

    async def save_deployment(self, deployment: VerdaDeployment) -> None:
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                """
                INSERT INTO deployments (
                    deployment_id, run_id, deployment_name, api_key, status, created_at, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(deployment_id) DO UPDATE SET
                    status = excluded.status,
                    payload_json = excluded.payload_json
                """,
                (
                    deployment.deployment_id,
                    deployment.run_id,
                    deployment.deployment_name,
                    deployment.api_key,
                    deployment.status,
                    deployment.created_at,
                    deployment.model_dump_json(),
                ),
            )
            await db.commit()

    async def get_deployment(self, deployment_id: str) -> VerdaDeployment | None:
        async with (
            aiosqlite.connect(self._db_path) as db,
            db.execute(
                "SELECT payload_json FROM deployments WHERE deployment_id = ?",
                (deployment_id,),
            ) as cur,
        ):
            row = await cur.fetchone()
            return VerdaDeployment.model_validate_json(row[0]) if row else None

    async def list_deployments(self, *, limit: int = 30) -> list[VerdaDeployment]:
        async with (
            aiosqlite.connect(self._db_path) as db,
            db.execute(
                "SELECT payload_json FROM deployments ORDER BY created_at DESC LIMIT ?",
                (max(1, min(limit, 100)),),
            ) as cur,
        ):
            rows = await cur.fetchall()
            return [VerdaDeployment.model_validate_json(r[0]) for r in rows]

    async def delete_deployment(self, deployment_id: str) -> bool:
        async with aiosqlite.connect(self._db_path) as db:
            cur = await db.execute(
                "DELETE FROM deployments WHERE deployment_id = ?", (deployment_id,)
            )
            await db.commit()
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Internal Verda & CREEM P&L Billing Ledger
    # ------------------------------------------------------------------

    async def save_ledger_entry(self, entry: BillingLedgerEntry) -> None:
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                """
                INSERT INTO billing_ledger (
                    ledger_id, session_id, run_id, creem_checkout_id, created_at, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(ledger_id) DO UPDATE SET
                    run_id = excluded.run_id,
                    payload_json = excluded.payload_json
                """,
                (
                    entry.ledger_id,
                    entry.session_id,
                    entry.run_id,
                    entry.creem_checkout_id,
                    entry.created_at,
                    entry.model_dump_json(),
                ),
            )
            await db.commit()

    async def get_ledger_by_session(
        self, session_id: str, *, billing_type: str = "onetime"
    ) -> BillingLedgerEntry | None:
        async with (
            aiosqlite.connect(self._db_path) as db,
            db.execute(
                "SELECT payload_json FROM billing_ledger WHERE session_id = ? ORDER BY created_at DESC",
                (session_id,),
            ) as cur,
        ):
            rows = await cur.fetchall()
            for r in rows:
                entry = BillingLedgerEntry.model_validate_json(r[0])
                if entry.billing_type == billing_type:
                    return entry
            return None

    async def list_ledger(self, *, limit: int = 50) -> list[BillingLedgerEntry]:
        async with (
            aiosqlite.connect(self._db_path) as db,
            db.execute(
                "SELECT payload_json FROM billing_ledger ORDER BY created_at DESC LIMIT ?",
                (max(1, min(limit, 100)),),
            ) as cur,
        ):
            rows = await cur.fetchall()
            return [BillingLedgerEntry.model_validate_json(r[0]) for r in rows]
