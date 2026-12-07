import json
import sqlite3
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from langgraph.checkpoint.sqlite import SqliteSaver

from opsrun_app.graph import Engine
from conftest import decision, stopped


def test_native_saver_rebuild_resume(engine):
    state = stopped(engine)
    assert isinstance(engine.saver, SqliteSaver)
    assert state["waiting_approval"] and state["next"] == ["approval_gate"]
    engine.close()
    rebuilt = Engine(engine.settings, engine.tools, engine.data_dir, engine.llm, verification_interval=0)
    try:
        assert rebuilt.state(state["thread_id"])["pending_action"] == state["pending_action"]
        result = rebuilt.resume(state["thread_id"], decision(state))
        assert result["stop_reason"] == "recovered"
        assert len(result["verification"]["samples"]) == 3
        assert all(s["ok"] for s in result["verification"]["samples"])
        assert rebuilt.ledger.records()[0]["dispatch_count"] == 1
        assert len(rebuilt.history(state["thread_id"])) > 5
    finally:
        rebuilt.close()


def test_actual_two_process_resume(tmp_path):
    code = '''
import sys
from pathlib import Path
from opsrun_app.config import demo_settings
from opsrun_app.docker_adapter import DemoAdapter
from opsrun_app.tools import Tools
from opsrun_app.graph import Engine
root=Path(sys.argv[1]); adapter=DemoAdapter(root/'demo.sqlite'); tools=Tools(demo_settings(),adapter)
tools.get_host_resources=lambda: {'disk_percent':10,'memory_percent':10}
engine=Engine(tools.settings,tools,root/'data',verification_interval=0)
if sys.argv[2]=='create':
    adapter.fault('opsrun-demo-app'); state=engine.diagnose('demo-app'); print(state['thread_id'])
else:
    tid=sys.argv[3]; state=engine.state(tid); action=state['pending_action']
    result=engine.resume(tid,{'decision':'approve','action_id':action['action_id'],'request_sha256':action['request_sha256']})
    assert result['verification']['ok']; assert result['stop_reason']=='recovered'
engine.close()
'''
    tid = subprocess.check_output([sys.executable, "-B", "-c", code, str(tmp_path), "create"], text=True).strip()
    subprocess.run([sys.executable, "-B", "-c", code, str(tmp_path), "resume", tid], check=True)
    with sqlite3.connect(tmp_path / "demo.sqlite") as db:
        assert db.execute("SELECT writes FROM demo").fetchone()[0] == 1


@pytest.mark.parametrize("choice,expected", [("reject", "rejected"), ("approve", "recovered")])
def test_decisions(engine, choice, expected):
    state = stopped(engine)
    result = engine.resume(state["thread_id"], decision(state, choice))
    assert result["stop_reason"] == expected
    assert len(engine.ledger.records()) == (choice == "approve")


def test_expired_approval(engine, monkeypatch):
    state = stopped(engine)
    monkeypatch.setattr("opsrun_app.graph.time.time", lambda: state["pending_action"]["expires_at"] + 1)
    result = engine.resume(state["thread_id"], decision(state))
    assert result["stop_reason"] == "approval_expired"
    assert engine.ledger.records() == []


@pytest.mark.parametrize("field", ["container_id", "image", "image_name"])
def test_target_drift_blocks(engine, monkeypatch, field):
    state = stopped(engine)
    original = engine.tools.inspect_container
    monkeypatch.setattr(engine.tools, "inspect_container", lambda t: {**original(t), field: "f" * 64})
    result = engine.resume(state["thread_id"], decision(state))
    assert result["stop_reason"] == "write_blocked"
    assert engine.ledger.records() == []


def test_mismatched_and_duplicate_approval(engine):
    state = stopped(engine)
    bad = {**decision(state), "request_sha256": "f" * 64}
    with pytest.raises(ValueError, match="mismatch"):
        engine.resume(state["thread_id"], bad)
    assert engine.state(state["thread_id"])["waiting_approval"]
    engine.resume(state["thread_id"], decision(state))
    with pytest.raises(ValueError, match="pending"):
        engine.resume(state["thread_id"], decision(state))
    assert len(engine.ledger.records()) == 1


def test_readonly_and_revoked_permissions(engine):
    engine.settings.targets[0].mode = "readonly"
    assert not stopped(engine)["waiting_approval"]
    engine.settings.targets[0].mode = "repairable"
    state = stopped(engine)
    engine.settings.targets[0].allowed_actions = []
    assert engine.resume(state["thread_id"], decision(state))["stop_reason"] == "write_blocked"
    assert not engine.ledger.records()


def test_timeout_unknown_blocks_new_action(engine, monkeypatch):
    calls = []
    def timeout(*args):
        calls.append(args)
        raise TimeoutError("password=do-not-persist")
    monkeypatch.setattr(engine.tools.adapter, "execute", timeout)
    state = stopped(engine)
    result = engine.resume(state["thread_id"], decision(state))
    assert result["stop_reason"] == "write_unknown"
    assert engine.ledger.records()[0]["status"] == "unknown"
    next_state = stopped(engine)
    assert engine.resume(next_state["thread_id"], decision(next_state))["stop_reason"] == "write_blocked"
    assert len(calls) == 1
    assert "do-not-persist" not in json.dumps(engine.history(state["thread_id"]))


def test_durable_intent_crash_window_blocks_target(engine):
    state = stopped(engine)
    with engine.ledger.connect() as db:
        db.execute("INSERT INTO actions VALUES ('crashed','demo-app','hash','intent',1,NULL,?)", ("d" * 64,))
    assert engine.resume(state["thread_id"], decision(state))["stop_reason"] == "write_blocked"
    assert len(engine.ledger.records()) == 1


def test_cross_engine_concurrent_clicks_single_dispatch(engine):
    state = stopped(engine)
    other = Engine(engine.settings, engine.tools, engine.data_dir, engine.llm, verification_interval=0)
    def attempt(e):
        try:
            return e.resume(state["thread_id"], decision(state))["stop_reason"]
        except ValueError:
            return "blocked"
    try:
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(attempt, [engine, other]))
        assert sorted(results) == ["blocked", "recovered"]
        assert len(engine.ledger.records()) == 1
    finally:
        other.close()


def test_independent_verification_can_fail(engine, monkeypatch):
    state = stopped(engine)
    monkeypatch.setattr(engine.tools, "probe_endpoint", lambda t: {"ok": False})
    result = engine.resume(state["thread_id"], decision(state))
    assert result["action_receipt"]["status"] == "succeeded"
    assert result["stop_reason"] == "recovery_failed"
    assert len(result["verification"]["samples"]) == 3


def test_second_stale_ticket_cannot_start_already_running_target(engine):
    first = stopped(engine)
    second = engine.diagnose("demo-app")
    assert engine.resume(first["thread_id"], decision(first))["stop_reason"] == "recovered"
    assert engine.resume(second["thread_id"], decision(second))["stop_reason"] == "write_blocked"
    assert len(engine.ledger.records()) == 1
