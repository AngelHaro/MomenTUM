"""Creem seller grants and prepaid training reservations in the application's SQLite database."""

import hashlib
import hmac
import json
import uuid

import aiosqlite
from fastapi import HTTPException


class MarketplaceStore:
    def __init__(self, path: str):
        self.path = path

    async def init(self):
        async with aiosqlite.connect(self.path) as db:
            await db.executescript("""
                CREATE TABLE IF NOT EXISTS agent_accounts (
                    grant_id TEXT PRIMARY KEY, key_hash TEXT UNIQUE NOT NULL,
                    test INTEGER NOT NULL, active INTEGER NOT NULL DEFAULT 1);
                CREATE TABLE IF NOT EXISTS agent_operations (
                    id TEXT PRIMARY KEY, grant_id TEXT NOT NULL, action TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS agent_revocations (
                    grant_id TEXT NOT NULL, order_id TEXT NOT NULL, PRIMARY KEY(grant_id, order_id));
                CREATE TABLE IF NOT EXISTS agent_orders (
                    id TEXT PRIMARY KEY, grant_id TEXT NOT NULL, revoked INTEGER NOT NULL DEFAULT 0,
                    job_id TEXT UNIQUE);
                CREATE TABLE IF NOT EXISTS agent_jobs (
                    id TEXT PRIMARY KEY, grant_id TEXT NOT NULL, request_key TEXT NOT NULL,
                    payload TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'queued',
                    UNIQUE(grant_id, request_key));
            """)

    async def apply(self, ask, settings):
        grant, op, action = ask.grantId, ask.operationId, ask.action
        secret = settings.marketplace_key_secret
        if not secret or not settings.marketplace_product_id:
            raise HTTPException(503, "Marketplace fulfillment is not configured.")
        if ask.productId != settings.marketplace_product_id:
            return {"status": "failed", "failure_reason": "Unrecognized training product"}
        # A retry must reproduce the original credential without storing it in plaintext.
        key = (
            "mom_"
            + hmac.new(
                secret.encode(), json.dumps([grant, op]).encode(), hashlib.sha256
            ).hexdigest()
        )
        answer = {"status": "ready"}
        if action == "provision":
            answer["env"] = {"MOMENTUM_API_KEY": key}
        async with aiosqlite.connect(self.path) as db:
            await db.execute("BEGIN IMMEDIATE")
            prior = await db.execute_fetchall(
                "SELECT grant_id, action FROM agent_operations WHERE id=?", (op,)
            )
            if prior:
                if prior[0] != (grant, action):
                    raise HTTPException(409, "Conflicting grant operation")
                return answer
            order = ask.order
            if action in {"provision", "top_up"}:
                if not ask.test and (not order or order.status != "paid"):
                    raise HTTPException(422, "Paid order required")
                order_id = order.id if order else op
                canceled = await db.execute_fetchall(
                    "SELECT 1 FROM agent_revocations WHERE grant_id=? AND order_id IN ('', ?)",
                    (grant, order_id),
                )
                if canceled:
                    return {"status": "failed", "failure_reason": "Purchase revoked"}
                if action == "provision":
                    await db.execute(
                        "INSERT INTO agent_accounts(grant_id,key_hash,test) VALUES(?,?,?)",
                        (grant, hashlib.sha256(key.encode()).hexdigest(), ask.test),
                    )
                active = await db.execute_fetchall(
                    "SELECT 1 FROM agent_accounts WHERE grant_id=? AND test=? AND active=1",
                    (grant, ask.test),
                )
                if not active:
                    raise HTTPException(409, "Grant unavailable")
                await db.execute(
                    "INSERT INTO agent_orders(id,grant_id) VALUES(?,?)", (order_id, grant)
                )
            elif action == "revoke":
                await db.execute(
                    "INSERT OR IGNORE INTO agent_revocations VALUES(?, ?)", (grant, "")
                )
                await db.execute(
                    "UPDATE agent_accounts SET active=0 WHERE grant_id=? AND test=?",
                    (grant, ask.test),
                )
            elif action == "revoke_credit":
                if not order:
                    raise HTTPException(422, "Order required")
                await db.execute(
                    "INSERT OR IGNORE INTO agent_revocations VALUES(?, ?)", (grant, order.id)
                )
                await db.execute(
                    "UPDATE agent_orders SET revoked=1 WHERE id=? AND grant_id=?", (order.id, grant)
                )
            await db.execute("INSERT INTO agent_operations VALUES(?,?,?)", (op, grant, action))
            await db.commit()
        return answer

    async def account(self, key):
        digest = hashlib.sha256(key.encode()).hexdigest()
        async with aiosqlite.connect(self.path) as db:
            rows = await db.execute_fetchall(
                """
                SELECT a.grant_id, a.test, count(o.id) FROM agent_accounts a
                LEFT JOIN agent_orders o ON o.grant_id=a.grant_id AND o.revoked=0 AND o.job_id IS NULL
                WHERE a.key_hash=? AND a.active=1 GROUP BY a.grant_id""",
                (digest,),
            )
        if not rows:
            raise HTTPException(401, "Invalid Marketplace key")
        return rows[0]

    async def reserve(self, grant, request_key, payload, listing_url):
        async with aiosqlite.connect(self.path) as db:
            await db.execute("BEGIN IMMEDIATE")
            prior = await db.execute_fetchall(
                "SELECT id,payload FROM agent_jobs WHERE grant_id=? AND request_key=?",
                (grant, request_key),
            )
            if prior:
                if payload != prior[0][1]:
                    raise HTTPException(409, "Idempotency-Key already used for a different request")
                return prior[0][0]
            job = "agent_" + uuid.uuid4().hex
            reserved = await db.execute(
                """
                UPDATE agent_orders SET job_id=? WHERE id=(SELECT o.id FROM agent_orders o
                JOIN agent_accounts a USING(grant_id) WHERE grant_id=? AND a.active=1 AND a.test=0
                AND o.revoked=0 AND o.job_id IS NULL ORDER BY o.rowid LIMIT 1)""",
                (job, grant),
            )
            if reserved.rowcount != 1:
                raise HTTPException(
                    402, {"message": "Purchase one Small training run", "purchase_url": listing_url}
                )
            await db.execute(
                "INSERT INTO agent_jobs(id,grant_id,request_key,payload) VALUES(?,?,?,?)",
                (job, grant, request_key, payload),
            )
            await db.commit()
            return job

    async def job(self, grant, job):
        async with aiosqlite.connect(self.path) as db:
            rows = await db.execute_fetchall(
                """
                SELECT j.state FROM agent_jobs j LEFT JOIN agent_orders o ON o.job_id=j.id
                WHERE j.grant_id=? AND j.id=? AND coalesce(o.revoked,0)=0""",
                (grant, job),
            )
        if not rows:
            raise HTTPException(404, "Job not found")
        return rows[0][0]

    async def queued(self):
        async with aiosqlite.connect(self.path) as db:
            return await db.execute_fetchall("""
                SELECT j.id,j.payload,o.id FROM agent_jobs j JOIN agent_orders o ON o.job_id=j.id
                JOIN agent_accounts a ON a.grant_id=j.grant_id WHERE j.state='queued'
                AND a.active=1 AND a.test=0 AND o.revoked=0 ORDER BY j.rowid LIMIT 1""")

    async def finish(self, job, state):
        async with aiosqlite.connect(self.path) as db:
            await db.execute("BEGIN IMMEDIATE")
            await db.execute("UPDATE agent_jobs SET state=? WHERE id=?", (state, job))
            if state == "failed":
                await db.execute("UPDATE agent_orders SET job_id=NULL WHERE job_id=?", (job,))
            await db.commit()
