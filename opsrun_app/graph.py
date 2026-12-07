import json
import sqlite3
import time
import uuid
from functools import partial
from contextlib import closing
from pathlib import Path
from typing import Any, TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from .ledger import Ledger
from .llm import DisabledLLM
from .store import Store
from .tools import redact

# LangGraph 0.2 LastValue.from_checkpoint treats None as an empty channel.
# Empty dict/string values keep ALL business fields present across process rebuilds.
EMPTY_FIELDS = {"diagnosis": {}, "validation": {}, "pending_action": {}, "approval_decision": {},
                "action_receipt": {}, "verification": {}, "proposal": {}, "stop_reason": "", "error": ""}


class OpsState(TypedDict, total=False):
    thread_id: str
    target_id: str
    issue: str
    force_llm: bool
    route: str
    observations: list[dict]
    tool_calls_count: int
    llm_calls_count: int
    diagnosis: dict | None
    validation: dict | None
    pending_action: dict | None
    approval_decision: dict | None
    action_receipt: dict | None
    verification: dict | None
    stop_reason: str | None
    error: str | None
    proposal: dict | None
    tool_repetitions: dict[str, int]
    approval_ttl_seconds: int


def clean(value):
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {k: clean(v) for k, v in value.items()}
    if isinstance(value, list):
        return [clean(v) for v in value]
    return value


def evidence(observations, tool, data):
    return {"evidence_id": f"e{len(observations) + 1}", "tool": tool, "collected_at": time.time(), "data": clean(data)}


class Engine:
    def __init__(self, settings, tools, data_dir, llm=None, verification_interval=1):
        self.settings, self.tools = settings, tools
        self.llm = llm or DisabledLLM()
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.data_dir / "checkpoints.sqlite"), check_same_thread=False)
        self.conn.execute("PRAGMA synchronous=FULL")
        self.saver = SqliteSaver(self.conn)
        self.ledger = Ledger(self.data_dir / "ledger.sqlite")
        self.store = Store(self.data_dir / "app.sqlite")
        self.verification_interval = verification_interval
        builder = StateGraph(OpsState)
        nodes = ["collect_baseline", "hybrid_router", "rule_diagnose", "llm_plan", "llm_request", "run_tool",
                 "synthesize_and_validate", "gate_check", "approval_gate", "execute_action", "verify_recovery"]
        for name in nodes:
            builder.add_node(name, partial(self._node, name))
        builder.add_edge(START, "collect_baseline")
        builder.add_edge("collect_baseline", "hybrid_router")
        builder.add_conditional_edges("hybrid_router", self._route, {"rule": "rule_diagnose", "llm": "llm_plan", "error": END})
        builder.add_edge("rule_diagnose", "gate_check")
        builder.add_conditional_edges("llm_plan", self._budget_route, {"stop": END, "request": "llm_request"})
        builder.add_conditional_edges("llm_request", self._proposal_route,
                                      {"stop": END, "tool": "run_tool", "diagnosis": "synthesize_and_validate"})
        builder.add_conditional_edges("run_tool", self._tool_route, {"stop": END, "continue": "llm_plan"})
        builder.add_edge("synthesize_and_validate", "gate_check")
        builder.add_conditional_edges("gate_check", self._gate_route, {"approval": "approval_gate", "done": END})
        builder.add_conditional_edges("approval_gate", self._approval_route, {"execute": "execute_action", "done": END})
        builder.add_conditional_edges("execute_action", self._execution_route, {"verify": "verify_recovery", "done": END})
        builder.add_edge("verify_recovery", END)
        self.graph = builder.compile(checkpointer=self.saver)

    def close(self):
        self.conn.close()

    @staticmethod
    def config(tid):
        return {"configurable": {"thread_id": tid}, "recursion_limit": 80}

    def _node(self, name, state):
        self.store.event(state["thread_id"], "node", {"name": name})
        # Do not catch GraphInterrupt: it must reach the LangGraph runtime unchanged.
        result = getattr(self, name)(state)
        result = {key: EMPTY_FIELDS.get(key) if value is None and key in EMPTY_FIELDS else value for key, value in result.items()}
        self.store.event(state["thread_id"], "update", {"node": name, "state": result})
        if "observations" in result:
            previous = len(state.get("observations", []))
            for item in result["observations"][previous:]:
                self.store.event(state["thread_id"], "evidence", item)
        return result

    def create(self, target_id, issue="health check", force_llm=False):
        self.settings.target(target_id)
        tid = uuid.uuid4().hex
        self.store.create(tid, target_id, redact(issue))
        return tid

    def run(self, tid, force_llm=False):
        ticket = self.store.ticket(tid)
        if not ticket:
            raise ValueError("Unknown ticket")
        initial = {"thread_id": tid, "target_id": ticket["target_id"], "issue": ticket["issue"],
                   "force_llm": force_llm, "route": "", "observations": [], "tool_calls_count": 0,
                   "llm_calls_count": 0, **EMPTY_FIELDS, "tool_repetitions": {},
                   "approval_ttl_seconds": self.settings.approval_ttl_seconds}
        return self._invoke(tid, initial, starting=True)

    def diagnose(self, target_id, issue="health check", force_llm=False):
        tid = self.create(target_id, issue, force_llm)
        return self.run(tid, force_llm)

    def resume(self, tid, decision):
        return self._invoke(tid, Command(resume=clean(decision)), decision=decision)

    def _invoke(self, tid, value, starting=False, decision=None):
        # Cross-process writer lock covers checkpoint read -> invoke -> checkpoint write.
        # Kept in a separate DB so node journaling never deadlocks. OS releases it on crash.
        with closing(sqlite3.connect(str(self.data_dir / "engine-lock.sqlite"), timeout=60)) as lock:
            lock.execute("BEGIN IMMEDIATE")
            snapshot = self.graph.get_state(self.config(tid))
            if starting and snapshot.values:
                raise ValueError("Ticket already started")
            if decision is not None:
                if not snapshot.values or "approval_gate" not in snapshot.next:
                    raise ValueError("No pending approval; duplicate or unknown ticket")
                request = snapshot.values["pending_action"]
                if decision.get("decision") not in {"approve", "reject"} or any(decision.get(k) != request[k] for k in ("action_id", "request_sha256")):
                    raise ValueError("Approval binding mismatch")
            self.store.status(tid, "running")
            try:
                # Native Command(resume=...) + native SqliteSaver; nodes journal as they execute.
                self.graph.invoke(value, self.config(tid))
                result = self.state(tid)
                self.store.status(tid, "waiting_approval" if result["waiting_approval"] else "done")
                self.store.event(tid, "settled", result)
                return result
            except Exception:
                self.store.status(tid, "error")
                self.store.event(tid, "workflow_error", {"error": "Workflow failed; inspect local configuration"})
                raise RuntimeError("Workflow failed; inspect local configuration") from None
            finally:
                lock.rollback()

    def state(self, tid):
        snapshot = self.graph.get_state(self.config(tid))
        if not snapshot.values:
            raise ValueError("Unknown or not-yet-started ticket")
        return {**snapshot.values, "waiting_approval": "approval_gate" in snapshot.next, "next": list(snapshot.next)}

    def history(self, tid):
        return [{"checkpoint_id": s.config["configurable"].get("checkpoint_id"), "next": list(s.next), "state": s.values}
                for s in self.graph.get_state_history(self.config(tid), limit=100)]

    def collect_baseline(self, s):
        obs = []
        try:
            for tool, args in [("inspect_container", {}), ("probe_endpoint", {}), ("get_host_resources", {})]:
                obs.append(evidence(obs, tool, self.tools.dispatch(s["target_id"], tool, args)))
            if obs[0]["data"]["running"]:
                obs.append(evidence(obs, "get_container_logs", self.tools.get_container_logs(s["target_id"])))
            return {"observations": obs, "tool_calls_count": len(obs)}
        except Exception:
            return {"observations": obs, "tool_calls_count": len(obs) + 1, "error": "Baseline collection failed", "stop_reason": "tool_error"}

    def hybrid_router(self, s):
        if s["error"]:
            return {"route": "error"}
        inspect, probe, host = [o["data"] for o in s["observations"][:3]]
        disk = max(host.get("disk_percent") or 0, host.get("docker_disk_percent") or 0) >= 95
        stopped = inspect["status"] in {"exited", "dead", "created"} or inspect.get("oom_killed")
        routine = s["issue"].strip().lower() in {"health check", "巡检", "健康检查", ""}
        healthy = inspect["running"] and inspect["health"] in {"healthy", "none"} and probe["ok"]
        import re
        if any(o["tool"] == "get_container_logs" and re.search(r"(?i)\b(error|fatal|panic|exception|traceback)\b", o["data"]["text"]) for o in s["observations"]):
            healthy = False
        return {"route": "rule" if not s["force_llm"] and (disk or stopped or (routine and healthy)) else "llm"}

    def rule_diagnose(self, s):
        inspect, _, host = [o["data"] for o in s["observations"][:3]]
        if max(host.get("disk_percent") or 0, host.get("docker_disk_percent") or 0) >= 95:
            summary, action, refs = "Host disk crisis (>=95%); free disk space and investigate manually", None, ["e3"]
        elif inspect.get("oom_killed"):
            summary, action, refs = "Container OOMKilled; investigate memory limits before repair", None, ["e1", "e3"]
        elif inspect["status"] in {"exited", "dead", "created"}:
            summary, action, refs = f"Container {inspect['status']}, exit code {inspect['exit_code']}", "start_container", ["e1"]
        else:
            summary, action, refs = "Container and registered health probes currently healthy", None, ["e1", "e2"]
        return {"diagnosis": {"summary": summary, "evidence_ids": refs, "action": action}, "validation": {"valid": True}}

    def llm_plan(self, s):
        if s["llm_calls_count"] >= self.settings.max_llm_calls:
            return {"stop_reason": "llm_budget"}
        if (self.settings.max_round_llm_calls is not None
                and self.store.llm_usage_summary()["total_calls"] >= self.settings.max_round_llm_calls):
            return {"stop_reason": "llm_budget"}
        # Persist the reservation in its own superstep before the request node executes.
        return {"llm_calls_count": s["llm_calls_count"] + 1}

    def llm_request(self, s):
        payload = {k: s[k] for k in ("issue", "observations", "llm_calls_count", "tool_calls_count")}
        if len(json.dumps(payload, ensure_ascii=False).encode()) > 14000:
            return {"stop_reason": "input_budget"}
        try:
            proposal = self.llm.plan(payload)
            if not isinstance(proposal, dict) or len(json.dumps(proposal).encode()) > 8192:
                raise ValueError("Invalid proposal")
            proposal = clean(proposal)
            if set(proposal) not in ({"tool", "args"}, {"diagnosis"}):
                raise ValueError("Invalid proposal shape")
            return {"proposal": proposal}
        except Exception:
            return {"stop_reason": "llm_error", "error": "LLM unavailable or response invalid"}

    def run_tool(self, s):
        p = s["proposal"]
        signature = json.dumps(p, sort_keys=True)
        repetitions = dict(s["tool_repetitions"])
        if repetitions.get(signature, 0) >= 2:
            return {"stop_reason": "tool_loop"}
        repetitions[signature] = repetitions.get(signature, 0) + 1
        try:
            if not isinstance(p["args"], dict):
                raise ValueError("Invalid args")
            data = self.tools.dispatch(s["target_id"], p["tool"], p["args"])
            obs = s["observations"]
            return {"observations": [*obs, evidence(obs, p["tool"], data)], "tool_repetitions": repetitions,
                    "tool_calls_count": s["tool_calls_count"] + 1}
        except Exception:
            return {"stop_reason": "tool_error", "error": "Tool request rejected or unavailable"}

    def synthesize_and_validate(self, s):
        d = s["proposal"].get("diagnosis")
        valid_ids = {o["evidence_id"] for o in s["observations"]}
        valid = (isinstance(d, dict) and set(d) == {"summary", "evidence_ids", "action"}
                 and isinstance(d["summary"], str) and 0 < len(d["summary"]) <= 2000
                 and isinstance(d["evidence_ids"], list) and bool(d["evidence_ids"])
                 and all(isinstance(ref, str) and ref in valid_ids for ref in d["evidence_ids"])
                 and d["action"] in (None, "start_container", "restart_container"))
        return {"diagnosis": d if valid else None, "validation": {"valid": bool(valid)},
                "stop_reason": None if valid else "invalid_evidence"}

    def gate_check(self, s):
        d = s["diagnosis"]
        if not d or not s["validation"]["valid"]:
            return {"stop_reason": s["stop_reason"] or "invalid_diagnosis"}
        target = self.settings.target(s["target_id"])
        action = d.get("action")
        if not action or target.mode != "repairable" or action not in target.allowed_actions:
            return {"stop_reason": "diagnosed"}
        inspect, probe, host = [o["data"] for o in s["observations"][:3]]
        safe = (max(host.get("disk_percent") or 0, host.get("docker_disk_percent") or 0) < 95
                and not inspect.get("oom_killed") and "e1" in d["evidence_ids"]
                and ((action == "start_container" and inspect["status"] in {"exited", "created"})
                     or (action == "restart_container" and inspect["running"] and not probe["ok"] and "e2" in d["evidence_ids"])))
        if not safe:
            return {"stop_reason": "unsafe_proposal"}
        return {"pending_action": self.ledger.prepare(s, target, action)}

    def approval_gate(self, s):
        decision = interrupt(s["pending_action"])
        request = s["pending_action"]
        if not isinstance(decision, dict) or any(decision.get(k) != request[k] for k in ("action_id", "request_sha256")):
            return {"stop_reason": "approval_mismatch"}
        if time.time() >= request["expires_at"]:
            return {"approval_decision": decision, "stop_reason": "approval_expired"}
        return {"approval_decision": decision, "stop_reason": None if decision.get("decision") == "approve" else "rejected"}

    def execute_action(self, s):
        try:
            receipt = self.ledger.execute(s["pending_action"], s["approval_decision"], self.tools)
            return {"action_receipt": receipt, "stop_reason": None if receipt["status"] == "succeeded" else "write_unknown"}
        except ValueError as exc:
            return {"stop_reason": "write_blocked", "error": str(exc)}
        except Exception:
            return {"stop_reason": "write_blocked", "error": "Write preflight failed"}

    def verify_recovery(self, s):
        samples = []
        for i in range(3):
            if i and self.verification_interval:
                time.sleep(self.verification_interval)
            try:
                inspected = self.tools.inspect_container(s["target_id"])
                probe = self.tools.probe_endpoint(s["target_id"])
                ok = inspected["running"] and inspected["container_id"] == s["pending_action"]["container_id"] and probe["ok"]
                samples.append({"ok": ok, "at": time.time(), "running": inspected["running"], "probe": probe})
            except Exception:
                samples.append({"ok": False, "at": time.time(), "error": "Verification sample failed"})
        ok = all(sample["ok"] for sample in samples)
        return {"verification": {"ok": ok, "samples": samples}, "stop_reason": "recovered" if ok else "recovery_failed"}

    @staticmethod
    def _route(s):
        return s["route"]

    @staticmethod
    def _budget_route(s):
        return "stop" if s["stop_reason"] else "request"

    @staticmethod
    def _proposal_route(s):
        return "stop" if s["stop_reason"] else ("tool" if "tool" in s["proposal"] else "diagnosis")

    @staticmethod
    def _tool_route(s):
        return "stop" if s["stop_reason"] else "continue"

    @staticmethod
    def _gate_route(s):
        return "approval" if s["pending_action"] else "done"

    @staticmethod
    def _approval_route(s):
        return "execute" if not s["stop_reason"] and s["approval_decision"].get("decision") == "approve" else "done"

    @staticmethod
    def _execution_route(s):
        return "verify" if s["action_receipt"] and s["action_receipt"]["status"] == "succeeded" else "done"
