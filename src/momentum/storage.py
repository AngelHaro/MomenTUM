"""Async SQLite persistence of sessions, runs, deployments, the billing ledger and hosting periods."""

from __future__ import annotations

import json
from pathlib import Path

import aiosqlite

from momentum.schemas import (
    BillingLedgerEntry,
    FineTuneRun,
    PlanningSession,
    RunListItem,
    VerdaDeployment,
    utc_now_iso,
)


class HostingAccessError(Exception):
    def __init__(self, message: str, status_code: int):
        super().__init__(message)
        self.status_code = status_code


class RunStore:
    """Stores sessions, fine-tuning runs, Verda deployments, and internal P&L billing entries."""

    def __init__(self, db_path: str = "data/verdaforge.db") -> None:
        self._db_path = db_path

    @property
    def database_path(self) -> str:
        return str(self._db_path)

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
            await db.execute("""CREATE TABLE IF NOT EXISTS hosting_usage (
                provider_line_id TEXT PRIMARY KEY, deployment_id TEXT NOT NULL, replica_minutes INTEGER NOT NULL,
                invoice_cents INTEGER NOT NULL, payload_json TEXT NOT NULL)""")
            await db.execute("""CREATE TABLE IF NOT EXISTS hosting_periods (
                session_id TEXT NOT NULL, starts INTEGER NOT NULL, ends INTEGER NOT NULL,
                request_limit INTEGER NOT NULL, used INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (session_id, starts))""")
            await db.execute("""CREATE TABLE IF NOT EXISTS creem_usage_outbox (
                event_id TEXT PRIMARY KEY, store_mode TEXT NOT NULL, payload TEXT NOT NULL,
                retry_after INTEGER NOT NULL DEFAULT 0, delivered INTEGER NOT NULL DEFAULT 0)""")
            await db.commit()

    # ------------------------------------------------------------------
    # Planning Sessions
    # ------------------------------------------------------------------

    async def has_marketplace_reservation(self, job: str, order: str | None) -> bool:
        async with aiosqlite.connect(self._db_path) as db:
            rows = await db.execute_fetchall(
                """
                SELECT 1 FROM agent_orders o JOIN agent_accounts a USING(grant_id)
                WHERE o.job_id=? AND o.id=? AND o.revoked=0 AND a.active=1 AND a.test=0
            """,
                (job, order),
            )
            return bool(rows)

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
            db.execute(
                "SELECT payload_json FROM sessions WHERE session_id = ?", (session_id,)
            ) as cur,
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
                "SELECT payload_json FROM sessions WHERE session_id NOT GLOB 'agent_*' ORDER BY created_at DESC LIMIT ?",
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
            await db.execute("BEGIN IMMEDIATE")
            async with db.execute(
                "SELECT payload_json FROM runs WHERE run_id=?", (run.run_id,)
            ) as cur:
                row = await cur.fetchone()
            previous = FineTuneRun.model_validate_json(row[0]) if row else None
            progress = run.progress
            if (
                previous
                and previous.status in {"completed", "failed"}
                and previous.status != run.status
            ):
                raise ValueError(f"Run {run.run_id} is already {previous.status}.")
            progress.revision = previous.progress.revision + 1 if previous else 1
            floor = previous.progress.progress_pct if previous else 0
            progress.progress_pct = (
                100 if run.status == "completed" else min(99, max(progress.progress_pct, floor))
            )
            progress.stage_number = 1 + sum(
                progress.progress_pct >= edge for edge in (5, 25, 35, 45, 95)
            )
            progress.heartbeat = utc_now_iso()
            progress.error = run.error_message
            progress.state = run.status
            progress.run_id = run.run_id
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
            if run.status == "completed" and (previous is None or previous.status != "completed"):
                async with db.execute(
                    "SELECT payload_json FROM sessions WHERE session_id=?", (run.session_id,)
                ) as cur:
                    session_row = await cur.fetchone()
                if session_row:
                    session = PlanningSession.model_validate_json(session_row[0])
                    if session.delivery_mode == "hosted":
                        event = {
                            "event_id": "training-" + session.session_id,
                            "name": "vf_training_completed",
                            "customer_id": session.hosting_customer_id,
                            "timestamp": utc_now_iso(),
                            "properties": {"subscription_id": session.subscription_id},
                        }
                        await db.execute(
                            "INSERT OR IGNORE INTO creem_usage_outbox(event_id, store_mode, payload) "
                            "VALUES (?, ?, ?)",
                            (event["event_id"], session.creem_mode, json.dumps(event)),
                        )
            await db.commit()

    async def session_training_spend(self, session_id: str) -> float:
        async with (
            aiosqlite.connect(self._db_path) as db,
            db.execute(
                "SELECT COALESCE(SUM(accrued_verda_usd),0) FROM runs WHERE session_id=?",
                (session_id,),
            ) as cursor,
        ):
            row = await cursor.fetchone()
        return float(row[0])

    async def latest_curated_run(self, session_id: str) -> FineTuneRun | None:
        async with (
            aiosqlite.connect(self._db_path) as db,
            db.execute(
                "SELECT payload_json FROM runs WHERE session_id=? AND json_type(payload_json, '$.dataset')='object' "
                "ORDER BY created_at DESC LIMIT 1",
                (session_id,),
            ) as cursor,
        ):
            row = await cursor.fetchone()
        return FineTuneRun.model_validate_json(row[0]) if row else None

    async def get_run(self, run_id: str) -> FineTuneRun | None:
        async with (
            aiosqlite.connect(self._db_path) as db,
            db.execute("SELECT payload_json FROM runs WHERE run_id = ?", (run_id,)) as cur,
        ):
            row = await cur.fetchone()
            if not row:
                return None
            run = FineTuneRun.model_validate_json(row[0])
            async with db.execute(
                "SELECT payload_json FROM deployments WHERE run_id=? ORDER BY created_at DESC LIMIT 1",
                (run_id,),
            ) as deployments:
                current = await deployments.fetchone()
            run.deployment = VerdaDeployment.model_validate_json(current[0]) if current else None
            return run

    async def list_runs(self, *, limit: int = 30) -> list[RunListItem]:
        async with (
            aiosqlite.connect(self._db_path) as db,
            db.execute(
                """
                SELECT run_id, session_id, title, model_id, status, fixed_price_usd,
                       accrued_verda_usd, final_accuracy, deployed, created_at
                FROM runs WHERE session_id NOT GLOB 'agent_*'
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

    async def reserve_deployment(self, dep: VerdaDeployment) -> tuple[VerdaDeployment, bool]:
        """Serialize activation, including provider POSTs with an uncertain outcome."""
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute("BEGIN IMMEDIATE")
            async with db.execute(
                "SELECT payload_json FROM deployments WHERE run_id=? ORDER BY created_at DESC LIMIT 1",
                (dep.run_id,),
            ) as cur:
                row = await cur.fetchone()
            if row:
                return VerdaDeployment.model_validate_json(row[0]), False
            await db.execute(
                "INSERT INTO deployments VALUES (?,?,?,?,?,?,?)",
                (
                    dep.deployment_id,
                    dep.run_id,
                    dep.deployment_name,
                    dep.api_key,
                    dep.status,
                    dep.created_at,
                    dep.model_dump_json(),
                ),
            )
            await db.commit()
            return dep, True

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

    async def get_session_by_subscription(self, subscription_id: str) -> PlanningSession | None:
        async with (
            aiosqlite.connect(self._db_path) as db,
            db.execute(
                "SELECT payload_json FROM sessions WHERE json_extract(payload_json, '$.subscription_id')=?",
                (subscription_id,),
            ) as cur,
        ):
            row = await cur.fetchone()
        return PlanningSession.model_validate_json(row[0]) if row else None

    async def get_session_by_hosting_product(self, product_id: str) -> PlanningSession | None:
        async with (
            aiosqlite.connect(self._db_path) as db,
            db.execute(
                "SELECT payload_json FROM sessions WHERE json_extract(payload_json, '$.delivery_mode') IS NULL AND json_extract(payload_json, '$.subscription_product_id')=?",
                (product_id,),
            ) as cur,
        ):
            row = await cur.fetchone()
        return PlanningSession.model_validate_json(row[0]) if row else None

    async def save_hosting_period(self, sid: str, starts: int, ends: int, limit: int) -> None:
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                "INSERT INTO hosting_periods(session_id, starts, ends, request_limit) "
                "VALUES (?, ?, ?, ?) ON CONFLICT(session_id, starts) DO NOTHING",
                (sid, starts, ends, limit),
            )
            await db.commit()

    async def has_hosting_period(self, sid: str) -> bool:
        async with (
            aiosqlite.connect(self._db_path) as db,
            db.execute(
                "SELECT 1 FROM hosting_periods WHERE session_id=? "
                "AND starts <= unixepoch() AND ends > unixepoch()",
                (sid,),
            ) as cur,
        ):
            return bool(await cur.fetchone())

    async def reserve_hosting_request(self, run_id: str) -> tuple[str, int]:
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute("BEGIN IMMEDIATE")
            async with db.execute(
                "SELECT p.session_id, starts, used, request_limit FROM hosting_periods p "
                "JOIN runs r ON r.session_id=p.session_id WHERE r.run_id=? AND starts<=unixepoch() "
                "AND ends>unixepoch() ORDER BY starts DESC LIMIT 1",
                (run_id,),
            ) as cur:
                period = await cur.fetchone()
            if period is None:
                raise HostingAccessError("Monthly hosting payment required.", 402)
            sid, starts, used, limit = period
            if used >= limit:
                raise HostingAccessError("Request limit reached for this billing period.", 429)
            await db.execute(
                "UPDATE hosting_periods SET used=used+1 WHERE session_id=? AND starts=?",
                (sid, starts),
            )
            await db.commit()
            return sid, starts

    async def refund_hosting_request(self, sid: str, starts: int) -> None:
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                "UPDATE hosting_periods SET used=used-1 WHERE session_id=? AND starts=? AND used>0",
                (sid, starts),
            )
            await db.commit()

    async def queue_usage(self, mode: str, event: dict) -> None:
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                "INSERT INTO creem_usage_outbox(event_id, store_mode, payload) "
                "VALUES (?, ?, ?) ON CONFLICT(event_id) DO NOTHING",
                (event["event_id"], mode, json.dumps(event)),
            )
            await db.commit()

    async def pending_usage(self) -> list:
        async with (
            aiosqlite.connect(self._db_path) as db,
            db.execute(
                "SELECT store_mode, payload FROM creem_usage_outbox WHERE delivered=0 "
                "AND retry_after<=unixepoch() ORDER BY rowid LIMIT 100"
            ) as cur,
        ):
            return [(mode, json.loads(payload)) for mode, payload in await cur.fetchall()]

    async def record_usage_delivery(self, event_id: str, delivered: bool) -> None:
        async with aiosqlite.connect(self._db_path) as db:
            await db.execute(
                "UPDATE creem_usage_outbox SET delivered=?, retry_after=unixepoch()+60 "
                "WHERE event_id=? AND delivered=0",
                (int(delivered), event_id),
            )
            await db.commit()

    async def hosting_usage(self, dep_id: str) -> dict:
        async with aiosqlite.connect(self._db_path) as db:
            async with db.execute(
                "SELECT SUM(replica_minutes), SUM(invoice_cents), COUNT(*) FROM hosting_usage WHERE deployment_id=?",
                (dep_id,),
            ) as cur:
                minutes, cents, count = await cur.fetchone()
            async with db.execute(
                "SELECT DISTINCT json_extract(payload_json,'$.usd_per_replica_minute') FROM hosting_usage WHERE deployment_id=?",
                (dep_id,),
            ) as cur:
                rates = [float(row[0]) for row in await cur.fetchall()]
        return {
            "replica_minutes": minutes or 0,
            "verified_usage_usd": (cents or 0) / 100,
            "verified_rates_usd_per_minute": sorted(set(rates)),
            "invoice_lines": count,
            "customer_charged_usd": 0.0,
        }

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
