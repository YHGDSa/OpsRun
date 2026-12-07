import json
import os
import stat
from types import SimpleNamespace

import httpx
import pytest

from opsrun_app.llm import DeepSeekClient


def test_key_loader_posix_owner_mode_and_no_follow(monkeypatch):
    seen = []
    fake_os = SimpleNamespace(name="posix", O_NOFOLLOW=0x20000, O_RDONLY=os.O_RDONLY,
                              getuid=lambda: 7, open=lambda path, flags: seen.append(flags) or 42,
                              close=lambda fd: None, read=lambda fd, n: b"FAKE_KEY",
                              fstat=lambda fd: SimpleNamespace(st_mode=stat.S_IFREG | 0o600, st_uid=7))
    monkeypatch.setattr("opsrun_app.llm.os", fake_os)
    assert DeepSeekClient("fake-file")._key() == "FAKE_KEY"
    assert seen[0] & fake_os.O_NOFOLLOW
    fake_os.fstat = lambda fd: SimpleNamespace(st_mode=stat.S_IFREG | 0o644, st_uid=7)
    with pytest.raises(ValueError):
        DeepSeekClient("fake-file")._key()
    fake_os.fstat = lambda fd: SimpleNamespace(st_mode=stat.S_IFREG | 0o600, st_uid=8)
    with pytest.raises(ValueError):
        DeepSeekClient("fake-file")._key()


def test_fake_key_never_reaches_checkpoints_events_or_api(engine, monkeypatch):
    from fastapi.testclient import TestClient
    from opsrun_app.api import create_app
    secret = "FAKE_CREDENTIAL_42"
    llm = DeepSeekClient("not-read")
    monkeypatch.setattr(llm, "_key", lambda: secret)
    original = httpx.AsyncClient
    requests = []
    def respond(request):
        requests.append(request)
        content = json.dumps({"diagnosis": {"summary": "Echo " + secret, "evidence_ids": ["e1"], "action": None}})
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})
    monkeypatch.setattr("opsrun_app.llm.httpx.AsyncClient", lambda **kw: original(**kw, transport=httpx.MockTransport(respond)))
    engine.llm = llm
    state = engine.diagnose("demo-app", force_llm=True)
    tid = state["thread_id"]
    assert requests[0].headers["authorization"] == "Bearer " + secret
    assert json.loads(requests[0].content)["max_tokens"] == 512
    assert secret not in json.dumps(engine.history(tid))
    assert secret not in json.dumps(engine.store.events(tid))
    monkeypatch.setattr("opsrun_app.llm.httpx.AsyncClient", original)
    with TestClient(create_app(engine=engine), base_url="http://localhost") as client:
        assert secret not in client.get(f"/api/tickets/{tid}").text
        assert secret not in client.get(f"/api/tickets/{tid}/events").text
    for path in engine.data_dir.glob("*.sqlite*"):
        assert secret.encode() not in path.read_bytes()


def test_provider_error_does_not_echo_key_or_response(monkeypatch):
    llm = DeepSeekClient("not-read")
    monkeypatch.setattr(llm, "_key", lambda: "FAKE_SECRET")
    original = httpx.AsyncClient
    monkeypatch.setattr("opsrun_app.llm.httpx.AsyncClient", lambda **kw: original(**kw, transport=httpx.MockTransport(lambda req: httpx.Response(403, text="FAKE_SECRET"))))
    with pytest.raises(RuntimeError) as result:
        llm.plan({"issue": "test"})
    assert "FAKE_SECRET" not in str(result.value)


def test_configurable_model_thinking_and_round_budget(engine, monkeypatch):
    llm = DeepSeekClient("not-read", model="deepseek-flash", disable_thinking=True, store=engine.store, max_round_calls=1)
    monkeypatch.setattr(llm, "_key", lambda: "FAKE_KEY")
    seen_bodies = []
    original = httpx.AsyncClient
    def respond(request):
        seen_bodies.append(json.loads(request.content))
        content = json.dumps({"diagnosis": {"summary": "OK", "evidence_ids": ["e1"], "action": None}})
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}], "usage": {"total_tokens": 42}})
    monkeypatch.setattr("opsrun_app.llm.httpx.AsyncClient", lambda **kw: original(**kw, transport=httpx.MockTransport(respond)))
    engine.settings.max_round_llm_calls = 1
    engine.llm = llm
    s1 = engine.diagnose("demo-app", force_llm=True)
    assert s1["stop_reason"] == "diagnosed"
    assert seen_bodies[0]["model"] == "deepseek-flash"
    assert seen_bodies[0]["thinking"] == {"type": "disabled"}
    assert engine.store.llm_usage_summary()["total_calls"] == 1
    # Second ticket hits durable round budget without sending a second HTTP request.
    s2 = engine.diagnose("demo-app", force_llm=True)
    assert s2["stop_reason"] == "llm_budget"
    assert len(seen_bodies) == 1
