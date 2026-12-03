"""Async SQLite persistence for VerdaForge fine-tuning runs and Verda deployments."""

from __future__ import annotations

from pathlib import Path

import aiosqlite

from app.schemas import FineTuneRun, RunListItem, VerdaDeployment


class RunStore:
    """Stores fine-tuning runs and active Verda deployments in SQLite."""

    def __init__(self, db_path: str = "data/verdaforge.db") -> None:
        self._db_path = db_path

    async def init(self) -> None:
        if self._db_path != ":memory:":
            Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    domain TEXT NOT NULL,
                    status TEXT NOT NULL,
                    budget_usd REAL NOT NULL,
                    spent_usd REAL NOT NULL,
                    final_model_id TEXT,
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
                "CREATE INDEX IF NOT EXISTS idx_runs_created ON runs (created_at DESC)"
            )
            await db.execute(
                "CREATE INDEX IF NOT EXISTS idx_deployments_run ON deployments (run_id)"
            )
            await db.commit()

    async def save_run(self, run: FineTuneRun) -> None:
        final_model = run.final_trial.model_id if run.final_trial else None
        final_acc = run.final_trial.evaluation.accuracy if run.final_trial else None
        deployed = 1 if run.deployment is not None else 0
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                """
                INSERT INTO runs (
                    run_id, title, domain, status, budget_usd, spent_usd,
                    final_model_id, final_accuracy, deployed, created_at, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    title = excluded.title,
                    domain = excluded.domain,
                    status = excluded.status,
                    budget_usd = excluded.budget_usd,
                    spent_usd = excluded.spent_usd,
                    final_model_id = excluded.final_model_id,
                    final_accuracy = excluded.final_accuracy,
                    deployed = excluded.deployed,
                    payload_json = excluded.payload_json
                """,
                (
                    run.run_id,
                    run.task_spec.title,
                    run.task_spec.domain,
                    run.status,
                    run.budget.total_budget_usd,
                    run.budget.spent_usd,
                    final_model,
                    final_acc,
                    deployed,
                    run.created_at,
                    run.model_dump_json(),
                ),
            )
            await db.commit()

    async def get_run(self, run_id: str) -> FineTuneRun | None:
        async with aiosqlite.connect(self._db_path) as db, db.execute(
            "SELECT payload_json FROM runs WHERE run_id = ?", (run_id,)
        ) as cursor:
            row = await cursor.fetchone()
            if not row:
                return None
            return FineTuneRun.model_validate_json(row[0])

    async def list_runs(self, *, limit: int = 30) -> list[RunListItem]:
        async with aiosqlite.connect(self._db_path) as db, db.execute(
            """
                SELECT run_id, title, domain, status, budget_usd, spent_usd,
                       final_model_id, final_accuracy, deployed, created_at
                FROM runs
                ORDER BY created_at DESC
                LIMIT ?
                """,
            (max(1, min(limit, 100)),),
        ) as cursor:
            rows = await cursor.fetchall()
            return [
                RunListItem(
                    run_id=r[0],
                    title=r[1],
                    domain=r[2],
                    status=r[3],
                    budget_usd=float(r[4]),
                    spent_usd=float(r[5]),
                    final_model_id=r[6],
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
        async with aiosqlite.connect(self._db_path) as db, db.execute(
            "SELECT payload_json FROM deployments WHERE deployment_id = ?",
            (deployment_id,),
        ) as cursor:
            row = await cursor.fetchone()
            if not row:
                return None
            return VerdaDeployment.model_validate_json(row[0])

    async def list_deployments(self, *, limit: int = 30) -> list[VerdaDeployment]:
        async with aiosqlite.connect(self._db_path) as db, db.execute(
            "SELECT payload_json FROM deployments ORDER BY created_at DESC LIMIT ?",
            (max(1, min(limit, 100)),),
        ) as cursor:
            rows = await cursor.fetchall()
            return [VerdaDeployment.model_validate_json(r[0]) for r in rows]

    async def delete_deployment(self, deployment_id: str) -> bool:
        async with aiosqlite.connect(self._db_path) as db:
            cur = await db.execute(
                "DELETE FROM deployments WHERE deployment_id = ?", (deployment_id,)
            )
            await db.commit()
            return cur.rowcount > 0
