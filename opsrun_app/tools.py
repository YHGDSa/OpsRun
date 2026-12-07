import hashlib
import re
import socket
from pathlib import Path

import httpx
import psutil


def redact(text):
    text = re.sub(r"(?i)\bBearer\s+[^\s\"',;]+", "Bearer [REDACTED]", str(text))
    text = re.sub(r'''(?ix)(["']?(?:api[_-]?key|password|secret|token|authorization)["']?\s*[:=]\s*)(?:"[^"]*"|'[^']*'|[^\s,;]+)''', r"\1[REDACTED]", text)
    return re.sub(r"\bsk-[a-zA-Z0-9_-]{8,}", "[REDACTED]", text)


class Tools:
    def __init__(self, settings, adapter):
        self.settings, self.adapter = settings, adapter

    def inspect_container(self, target_id):
        return self.adapter.inspect(self.settings.target(target_id).container_name)

    def get_container_logs(self, target_id, since_seconds=300, tail=100, keyword=None):
        target = self.settings.target(target_id)
        if type(since_seconds) is not int or not 1 <= since_seconds <= 3600 or type(tail) is not int or not 1 <= tail <= 1000:
            raise ValueError("Invalid bounded log window")
        if keyword is not None and (not isinstance(keyword, str) or len(keyword) > 100):
            raise ValueError("Invalid keyword")
        content = redact(self.adapter.logs(target.container_name, since_seconds, tail))
        if keyword:
            content = "\n".join(line for line in content.splitlines() if keyword.lower() in line.lower())
        return {"text": content.encode()[:16384].decode(errors="ignore"), "tail": tail, "since_seconds": since_seconds}

    def probe_endpoint(self, target_id):
        target = self.settings.target(target_id)
        probe = target.probe
        if probe.type == "none":
            return {"ok": True, "type": "none", "skipped": True}
        if hasattr(self.adapter, "probe"):
            return self.adapter.probe(target.container_name)
        try:
            if probe.type == "http":
                with httpx.Client(timeout=probe.timeout_seconds, follow_redirects=False, trust_env=False) as client:
                    with client.stream("GET", probe.url) as response:
                        return {"ok": response.status_code == probe.expected_status, "type": "http", "status": response.status_code}
            with socket.create_connection((probe.host, probe.port), timeout=probe.timeout_seconds):
                return {"ok": True, "type": "tcp"}
        except (httpx.HTTPError, OSError):
            return {"ok": False, "type": probe.type, "error": "probe_failed"}

    def get_host_resources(self):
        disks = {}
        for key, path in [("root", Path.cwd().anchor), ("docker", self.settings.host.docker_data_dir)]:
            try:
                disks[key] = psutil.disk_usage(str(path)).percent
            except OSError:
                disks[key] = None
        try:
            load = list(psutil.getloadavg())
        except (OSError, AttributeError):
            load = None
        return {"disk_percent": disks["root"], "docker_disk_percent": disks["docker"],
                "memory_percent": psutil.virtual_memory().percent, "load_average": load}

    def search_runbook(self, query, top_k=5):
        if not isinstance(query, str) or not 1 <= len(query) <= 200 or type(top_k) is not int or not 1 <= top_k <= 5:
            raise ValueError("Invalid runbook query")
        root = Path(self.settings.host.runbooks_dir).resolve()
        terms = query.lower().split()
        matches = []
        for path in sorted(root.rglob("*"))[:1000]:
            if path.suffix.lower() not in {".md", ".txt"} or path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(root):
                continue
            if path.stat().st_size > 1024 * 1024:
                continue
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            for start in range(0, len(lines), 20):
                raw = "\n".join(lines[start:start + 20])
                score = sum(term in raw.lower() for term in terms)
                if score:
                    matches.append((score, {"file": str(path.relative_to(root)), "start_line": start + 1,
                                            "end_line": min(start + 20, len(lines)), "text": redact(raw),
                                            "sha256": hashlib.sha256(raw.encode()).hexdigest()}))
        return [item for _, item in sorted(matches, key=lambda x: -x[0])[:top_k]]

    def dispatch(self, target_id, name, args):
        if name == "get_host_resources" and not args:
            return self.get_host_resources()
        if name == "search_runbook":
            return self.search_runbook(**args)
        if name not in {"inspect_container", "get_container_logs", "probe_endpoint"}:
            raise ValueError("Tool not allowed")
        if "target_id" in args:
            raise ValueError("Tool target is bound to the current ticket")
        return getattr(self, name)(target_id, **args)
