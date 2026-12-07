import json
import subprocess
from unittest.mock import patch

import httpx
import pytest
from pydantic import ValidationError

from opsrun_app.config import Probe, Settings, Target, load_config
from opsrun_app.docker_adapter import DockerAdapter, public_inspect
from opsrun_app.tools import Tools, redact


@pytest.mark.parametrize("change", [{"mode": "root"}, {"id": "--bad"}, {"container_name": "a;rm -rf"},
                                   {"allowed_actions": ["remove_container"]}, {"unexpected": True}])
def test_invalid_targets(change):
    with pytest.raises(ValidationError):
        Target.model_validate({"id": "t", "container_name": "c", **change})


def test_duplicate_target_and_config_paths(tmp_path):
    target = Target(id="t", container_name="c")
    with pytest.raises(ValidationError):
        Settings(targets=[target, target])
    config = tmp_path / "config.yaml"
    config.write_text("host:\n  runbooks_dir: books\nkey_file: ./keys/my-key\nllm_model: deepseek-flash\nmax_round_llm_calls: 36\ntargets:\n  - id: app\n    container_name: app\n")
    loaded = load_config(config)
    assert loaded.host.runbooks_dir == str(tmp_path / "books")
    assert loaded.key_file == str(tmp_path / "keys" / "my-key")
    assert loaded.llm_model == "deepseek-flash"
    assert loaded.max_round_llm_calls == 36


@pytest.mark.parametrize("url", ["file:///etc/passwd", "http://user:pass@localhost/", "gopher://localhost", "http://"])
def test_invalid_probe(url):
    with pytest.raises(ValidationError):
        Probe(type="http", url=url)


def test_allowlist_ssrf_and_tool_binding(engine):
    for tool in ["inspect_container", "probe_endpoint", "get_container_logs"]:
        with pytest.raises(ValueError):
            getattr(engine.tools, tool)("not-registered")
    with pytest.raises(TypeError):
        engine.tools.probe_endpoint("demo-app", url="http://evil/")
    with pytest.raises(ValueError):
        engine.tools.dispatch("demo-app", "inspect_container", {"target_id": "other"})
    with pytest.raises(ValueError):
        engine.tools.dispatch("demo-app", "shell", {"command": "id"})


def test_http_probe_no_redirect_no_env(engine, monkeypatch):
    # Real probe path, backed by an HTTP transport rather than a demo override.
    tools = Tools(engine.settings, object())
    original = httpx.Client
    seen = []
    def client(**kwargs):
        seen.append(kwargs)
        return original(**kwargs, transport=httpx.MockTransport(lambda req: httpx.Response(302, headers={"location": "http://evil/"})))
    monkeypatch.setattr("opsrun_app.tools.httpx.Client", client)
    assert tools.probe_endpoint("demo-app")["ok"] is False
    assert seen[0]["follow_redirects"] is False and seen[0]["trust_env"] is False


def test_inspect_omits_env_health_log_and_labels():
    raw = {"Id": "a" * 64, "Config": {"Image": "test:v1", "Env": ["SECRET=topsecret"], "Labels": {"token": "topsecret"}},
           "State": {"Status": "running", "Health": {"Status": "healthy", "Log": ["topsecret"]}}}
    assert "topsecret" not in json.dumps(public_inspect(raw))
    with pytest.raises(ValueError):
        public_inspect({"Id": "short"})


def test_docker_argument_vectors_and_timeout():
    adapter = DockerAdapter("unix:///var/run/docker.sock")
    with patch.object(adapter, "_run", return_value=json.dumps([{"Id": "a" * 64}])) as run:
        adapter.inspect("registered")
        assert run.call_args.args[0] == ["inspect", "--type", "container", "registered"]
    with patch("opsrun_app.docker_adapter.subprocess.run", side_effect=subprocess.TimeoutExpired("docker", 5)) as run:
        with pytest.raises(TimeoutError):
            adapter.execute("restart_container", "a" * 64)
        assert run.call_args.kwargs["shell"] is False
        assert run.call_args.args[0][-2:] == ["restart", "a" * 64]


def test_logs_redaction_cap_filter(engine, monkeypatch):
    content = 'Bearer abcdef api_key=secret password="hello world" {"token":"sensitive"}\n' + "界" * 20000
    monkeypatch.setattr(engine.tools.adapter, "logs", lambda *args: content)
    result = engine.tools.get_container_logs("demo-app")
    assert len(result["text"].encode()) <= 16384
    assert all(secret not in result["text"] for secret in ["abcdef", "=secret", "hello world", "sensitive"])
    assert engine.tools.get_container_logs("demo-app", keyword="nomatch")["text"] == ""
    with pytest.raises(ValueError):
        engine.tools.get_container_logs("demo-app", tail=1001)
    assert "sk-123456789" not in redact("sk-123456789")


def test_runbook_real_file_lines_hash(engine, tmp_path):
    import hashlib
    book = tmp_path / "books"
    book.mkdir()
    text = "# Recovery\nStart stopped service after approval."
    (book / "guide.md").write_text(text)
    engine.settings.host.runbooks_dir = str(book)
    result = engine.tools.search_runbook("stopped")[0]
    assert result == {"file": "guide.md", "start_line": 1, "end_line": 2, "text": text,
                      "sha256": hashlib.sha256(text.encode()).hexdigest()}
    assert engine.tools.search_runbook("not-present") == []
    with pytest.raises(ValueError):
        engine.tools.search_runbook("x", top_k=6)
