import pytest

from conftest import stopped


@pytest.mark.parametrize("fault", ["exited", "oom", "disk", "healthy"])
def test_fast_paths_zero_llm(engine, monkeypatch, fault):
    if fault == "exited":
        engine.tools.adapter.fault("opsrun-demo-app")
    if fault == "oom":
        original = engine.tools.inspect_container
        monkeypatch.setattr(engine.tools, "inspect_container", lambda t: {**original(t), "oom_killed": True})
    if fault == "disk":
        monkeypatch.setattr(engine.tools, "get_host_resources", lambda: {"disk_percent": 95})
    state = engine.diagnose("demo-app")
    assert state["route"] == "rule" and state["llm_calls_count"] == 0
    if fault in {"disk", "oom"}:
        assert not state["pending_action"]


@pytest.mark.parametrize("issue,force", [("为什么刚才重启？", False), ("health check", True)])
def test_natural_language_and_force_use_llm(engine, issue, force):
    state = engine.diagnose("demo-app", issue, force)
    assert state["route"] == "llm" and state["llm_calls_count"] == 2
    assert state["validation"]["valid"]
    assert {"get_container_logs", "search_runbook"} <= {o["tool"] for o in state["observations"]}


def test_running_bad_probe_and_restarting_use_llm(engine, monkeypatch):
    monkeypatch.setattr(engine.tools, "probe_endpoint", lambda t: {"ok": False})
    assert engine.diagnose("demo-app")["route"] == "llm"
    original = engine.tools.inspect_container
    monkeypatch.setattr(engine.tools, "inspect_container", lambda t: {**original(t), "status": "restarting", "running": False})
    assert engine.diagnose("demo-app")["route"] == "llm"


def test_ambiguous_error_logs_route_to_llm(engine, monkeypatch):
    monkeypatch.setattr(engine.tools.adapter, "logs", lambda *args: "ERROR upstream sporadic timeout")
    assert engine.diagnose("demo-app")["route"] == "llm"


class Planner:
    def __init__(self, proposal):
        self.proposal = proposal
    def plan(self, payload):
        return self.proposal


@pytest.mark.parametrize("refs", [["e999"], [], [1]])
def test_invalid_evidence_never_approves(engine, refs):
    engine.llm = Planner({"diagnosis": {"summary": "Claim", "evidence_ids": refs, "action": "restart_container"}})
    state = engine.diagnose("demo-app", force_llm=True)
    assert state["stop_reason"] == "invalid_evidence" and not state["pending_action"]


def test_loop_and_call_budget(engine):
    engine.llm = Planner({"tool": "inspect_container", "args": {}})
    state = engine.diagnose("demo-app", force_llm=True)
    assert state["stop_reason"] == "tool_loop" and state["tool_calls_count"] == 6
    engine.settings.max_llm_calls = 1
    state = engine.diagnose("demo-app", force_llm=True)
    assert state["stop_reason"] == "llm_budget" and state["llm_calls_count"] == 1


def test_input_budget_and_unavailable_llm(engine, monkeypatch):
    monkeypatch.setattr(engine.tools.adapter, "logs", lambda *args: "x" * 16384)
    state = engine.diagnose("demo-app", force_llm=True)
    assert state["stop_reason"] == "input_budget"
    monkeypatch.setattr(engine.tools.adapter, "logs", lambda *args: "short log")
    from opsrun_app.llm import DisabledLLM
    engine.llm = DisabledLLM()
    assert engine.diagnose("demo-app", force_llm=True)["stop_reason"] == "llm_error"


@pytest.mark.parametrize("proposal", [None, {"shell": "id"}, {"tool": "probe_endpoint", "args": {"url": "http://evil"}}])
def test_invalid_model_requests_fail_closed(engine, proposal):
    engine.llm = Planner(proposal)
    state = engine.diagnose("demo-app", force_llm=True)
    assert state["stop_reason"] in {"llm_error", "tool_error"}
    assert not state["waiting_approval"]
