"""Durable ticket index, replayable SSE journal and watcher cooldown."""
import json
import sqlite3
import time
from contextlib import contextmanager


class Store:
    def __init__(self, path):
        self.path = str(path)
        with self.tx() as db:
            db.execute("CREATE TABLE IF NOT EXISTS tickets(thread_id TEXT PRIMARY KEY,target_id TEXT,issue TEXT,status TEXT,created REAL)")
            db.execute("CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY AUTOINCREMENT,thread_id TEXT,kind TEXT,payload TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS cooldown(target_id TEXT PRIMARY KEY,last_created REAL)")
            db.execute("CREATE TABLE IF NOT EXISTS options(key TEXT PRIMARY KEY,value TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS llm_calls(id INTEGER PRIMARY KEY AUTOINCREMENT,model TEXT,status TEXT,created REAL,usage TEXT)")

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        try:
            db.row_factory = sqlite3.Row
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

    def ticket(self, tid):
        with self.connect() as db:
            row = db.execute("SELECT * FROM tickets WHERE thread_id=?", (tid,)).fetchone()
            return dict(row) if row else None

    def create(self, tid, target, issue):
        with self.tx() as db:
            db.execute("INSERT INTO tickets VALUES (?,?,?,'queued',?)", (tid, target, issue, time.time()))

    def status(self, tid, status):
        with self.tx() as db:
            db.execute("UPDATE tickets SET status=? WHERE thread_id=?", (status, tid))

    def tickets(self):
        with self.connect() as db:
            return [dict(r) for r in db.execute("SELECT * FROM tickets ORDER BY created DESC LIMIT 200")]

    def event(self, tid, kind, payload):
        with self.tx() as db:
            db.execute("INSERT INTO events(thread_id,kind,payload) VALUES (?,?,?)", (tid, kind, json.dumps(payload, ensure_ascii=False)))

    def events(self, tid, after=0):
        with self.connect() as db:
            return [{"id": r["id"], "kind": r["kind"], "payload": json.loads(r["payload"])}
                    for r in db.execute("SELECT * FROM events WHERE thread_id=? AND id>? ORDER BY id LIMIT 200", (tid, after))]

    def claim_alert(self, target, cooldown):
        with self.tx() as db:
            now = time.time()
            row = db.execute("SELECT last_created FROM cooldown WHERE target_id=?", (target,)).fetchone()
            if row and now - row[0] < cooldown:
                return False
            db.execute("INSERT OR REPLACE INTO cooldown VALUES (?,?)", (target, now))
            return True

    def watcher_enabled(self, default):
        with self.connect() as db:
            row = db.execute("SELECT value FROM options WHERE key='watcher' ").fetchone()
            return json.loads(row[0]) if row else default

    def set_watcher(self, enabled):
        with self.tx() as db:
            db.execute("INSERT OR REPLACE INTO options VALUES ('watcher',?)", (json.dumps(enabled),))

    def reserve_llm_call(self, model, limit):
        with self.tx() as db:
            count = db.execute("SELECT COUNT(*) FROM llm_calls").fetchone()[0]
            if limit is not None and count >= limit:
                return None
            cur = db.execute("INSERT INTO llm_calls(model,status,created,usage) VALUES (?,'intent',?,NULL)", (model, time.time()))
            return cur.lastrowid

    def finish_llm_call(self, call_id, status, usage=None):
        with self.tx() as db:
            db.execute("UPDATE llm_calls SET status=?,usage=? WHERE id=?",
                       (status, json.dumps(usage, ensure_ascii=False) if usage is not None else None, call_id))

    def llm_usage_summary(self):
        with self.connect() as db:
            rows = [dict(r) for r in db.execute("SELECT * FROM llm_calls ORDER BY id")]
        return {"total_calls": len(rows), "calls": rows}
