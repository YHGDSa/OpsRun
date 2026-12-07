from fastapi.testclient import TestClient

from opsrun_app.api import create_app
from conftest import decision


def test_demo_api_restart_pending_approval(tmp_path):
    app = create_app(demo=True, data_dir=tmp_path)
    app.state.engine.verification_interval = 0
    with TestClient(app, base_url="http://localhost") as client:
        assert client.get("/api/targets").json()["targets"][0]["inspect"]["running"]
        client.post("/api/demo/demo-app/fault")
        tid = client.post("/api/diagnoses", json={"target_id": "demo-app", "force_llm": True}).json()["thread_id"]
        state = client.get(f"/api/tickets/{tid}").json()
        assert state["waiting_approval"] and state["route"] == "llm"
    rebuilt = create_app(demo=True, data_dir=tmp_path)
    rebuilt.state.engine.verification_interval = 0
    with TestClient(rebuilt, base_url="http://localhost") as client:
        recovered = client.get(f"/api/tickets/{tid}").json()
        assert recovered["pending_action"] == state["pending_action"]
        result = client.post(f"/api/tickets/{tid}/approval", json=decision(recovered)).json()
        assert result["verification"]["ok"]
        assert len(result["verification"]["samples"]) == 3
        assert client.get("/api/targets").json()["targets"][0]["inspect"]["running"]
        assert rebuilt.state.engine.ledger.records()[0]["dispatch_count"] == 1
