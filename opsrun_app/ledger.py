"""Crash-safe single-dispatch ledger. An intent without a receipt blocks the target."""
import hashlib
import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


class Ledger:
    def __init__(self, path):
        self.path = str(path)
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with self.tx() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS actions (
                action_id TEXT PRIMARY KEY, target_id TEXT, request_sha256 TEXT,
                status TEXT, dispatch_count INTEGER CHECK(dispatch_count=1), receipt TEXT, container_id TEXT)""")
            if "container_id" not in {row[1] for row in db.execute("PRAGMA table_info(actions)")}:
                db.execute("ALTER TABLE actions ADD COLUMN container_id TEXT")

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        try:
            db.execute("PRAGMA synchronous=FULL")
            yield db
        finally:
            db.close()

    @contextmanager
    def tx(self):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise

    def prepare(self, state, target, action):
        observed = state["observations"][0]["data"]
        request = {"action_id": uuid.uuid4().hex, "thread_id": state["thread_id"], "target_id": target.id,
                   "action": action, "container_name": target.container_name, "container_id": observed["container_id"],
                   "image": observed["image"], "image_name": observed.get("image_name"), "status": observed["status"],
                   "diagnosis": state["diagnosis"], "evidence_ids": state["diagnosis"]["evidence_ids"],
                   "expires_at": time.time() + state["approval_ttl_seconds"]}
        return {**request, "request_sha256": digest(request)}

    def execute(self, request, decision, tools):
        target = tools.settings.target(request["target_id"])
        action = request["action"]
        if target.mode != "repairable" or action not in target.allowed_actions or action not in {"start_container", "restart_container"}:
            raise ValueError("Write not authorized for target")
        payload = {k: v for k, v in request.items() if k != "request_sha256"}
        if digest(payload) != request["request_sha256"] or any(decision.get(k) != request[k] for k in ("action_id", "request_sha256")) or decision.get("decision") != "approve":
            raise ValueError("Approval binding mismatch")
        if time.time() >= request["expires_at"]:
            raise ValueError("Approval expired")
        with self.tx() as db:
            if db.execute("SELECT 1 FROM actions WHERE action_id=? OR ((target_id=? OR container_id=?) AND status IN ('intent','unknown'))",
                          (request["action_id"], target.id, request["container_id"])).fetchone():
                raise ValueError("Duplicate action or unresolved write; reconcile manually")
            current = tools.inspect_container(target.id)
            if target.container_name != request["container_name"] or any(current[k] != request[k] for k in ("container_id", "image", "image_name")):
                raise ValueError("Target fingerprint drift")
            if (action == "start_container" and current["status"] not in {"exited", "created"}) or (action == "restart_container" and not current["running"]):
                raise ValueError("Target state changed; diagnose again")
            # The intent is durable BEFORE dispatch; process death now fails closed.
            db.execute("INSERT INTO actions VALUES (?,?,?,'intent',1,NULL,?)",
                       (request["action_id"], target.id, request["request_sha256"], request["container_id"]))
        try:
            tools.adapter.execute(action, request["container_id"])
            receipt = {"status": "succeeded", "dispatch_count": 1, "action_id": request["action_id"]}
        except Exception:
            # Even a nonzero CLI exit may follow a partial write. Never automatically retry.
            receipt = {"status": "unknown", "dispatch_count": 1, "action_id": request["action_id"],
                       "error": "Write result unknown; manual reconciliation required"}
        with self.tx() as db:
            db.execute("UPDATE actions SET status=?,receipt=? WHERE action_id=?",
                       (receipt["status"], json.dumps(receipt), request["action_id"]))
        return receipt

    def records(self):
        with self.connect() as db:
            db.row_factory = sqlite3.Row
            return [dict(r) for r in db.execute("SELECT * FROM actions")]
