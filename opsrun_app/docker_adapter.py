"""Docker CLI uses argument vectors, an explicit daemon and bounded reads. No shell."""
import json
import re
import sqlite3
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path


def public_inspect(raw):
    state = raw.get("State", {})
    cid = raw.get("Id", "")
    if not re.fullmatch(r"[0-9a-f]{64}", cid):
        raise ValueError("Docker did not return a full container ID")
    return {"container_id": cid, "name": raw.get("Name", "").lstrip("/"),
            "image": raw.get("Image", ""), "image_name": raw.get("Config", {}).get("Image", ""),
            "status": state.get("Status", "unknown"), "running": bool(state.get("Running")),
            "exit_code": state.get("ExitCode"), "oom_killed": bool(state.get("OOMKilled")),
            "restart_count": raw.get("RestartCount", 0), "started_at": state.get("StartedAt"),
            "health": state.get("Health", {}).get("Status", "none"),
            "ports": raw.get("NetworkSettings", {}).get("Ports", {})}


class DockerAdapter:
    def __init__(self, socket):
        self.socket = socket

    def _run(self, args, limit=16384, timeout=5):
        with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
            try:
                subprocess.run(["docker", "--host", self.socket, *args], shell=False,
                               stdout=output, stderr=errors, timeout=timeout, check=True)
            except subprocess.TimeoutExpired:
                raise TimeoutError("Docker command result unknown") from None
            except (OSError, subprocess.CalledProcessError):
                raise RuntimeError("Docker command failed; inspect daemon locally") from None
            output.seek(0)
            return output.read(limit).decode("utf-8", errors="replace")

    def inspect(self, name):
        return public_inspect(json.loads(self._run(["inspect", "--type", "container", name], 1024 * 1024))[0])

    def logs(self, name, since_seconds, tail):
        # Docker writes application stderr logs to its stderr; merge both streams for logs only.
        with tempfile.TemporaryFile() as output:
            try:
                subprocess.run(["docker", "--host", self.socket, "logs", "--since", f"{since_seconds}s",
                                "--tail", str(tail), name], stdout=output, stderr=output,
                               shell=False, timeout=5, check=True)
            except Exception:
                raise RuntimeError("Docker logs unavailable") from None
            output.seek(0)
            return output.read(16384).decode("utf-8", errors="replace")

    def execute(self, action, container_id):
        if action not in {"start_container", "restart_container"} or not re.fullmatch(r"[0-9a-f]{64}", container_id):
            raise ValueError("Invalid controlled Docker action")
        self._run([{"start_container": "start", "restart_container": "restart"}[action], container_id], timeout=10)


class DemoAdapter:
    """SQLite-backed simulator, explicitly labelled demo; survives application restarts."""
    def __init__(self, path):
        self.path = str(path)
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS demo (name TEXT PRIMARY KEY, status TEXT, cid TEXT, writes INTEGER)")
            db.execute("INSERT OR IGNORE INTO demo VALUES (?, 'running', ?, 0)", ("opsrun-demo-app", "d" * 64))

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path)
        try:
            with db:
                yield db
        finally:
            db.close()

    def inspect(self, name):
        with self.connect() as db:
            row = db.execute("SELECT status,cid,writes FROM demo WHERE name=?", (name,)).fetchone()
        if not row:
            raise ValueError("Unknown demo container")
        return {"container_id": row[1], "name": name, "image": "sha256:" + "a" * 64,
                "image_name": "opsrun/demo:local", "status": row[0], "running": row[0] == "running",
                "exit_code": 0 if row[0] == "running" else 1, "oom_killed": False,
                "restart_count": row[2], "health": "healthy" if row[0] == "running" else "unhealthy", "ports": {}}

    def logs(self, name, since_seconds, tail):
        return "demo: serving health checks" if self.inspect(name)["running"] else "demo: process exited; service unavailable"

    def probe(self, name):
        return {"ok": self.inspect(name)["running"], "type": "http", "demo": True}

    def execute(self, action, container_id):
        if action not in {"start_container", "restart_container"}:
            raise ValueError("Invalid demo action")
        with self.connect() as db:
            cur = db.execute("UPDATE demo SET status='running',writes=writes+1 WHERE cid=?", (container_id,))
            if cur.rowcount != 1:
                raise ValueError("Demo target drift")

    def fault(self, name):
        with self.connect() as db:
            db.execute("UPDATE demo SET status='exited' WHERE name=?", (name,))
