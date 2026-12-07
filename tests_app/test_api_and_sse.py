import asyncio
import json

from fastapi.testclient import TestClient

from opsrun_app.api import create_app
from opsrun_app.watcher import Watcher
from conftest import decision


def test_api_targets_approval_and_sse_replay(engine):
    with TestClient(create_app(demo=True, engine=engine), base_url="http://localhost") as client:
        assert client.get("/").status_code == 200
        targets = client.get("/api/targets").json()
        assert targets["demo"] and targets["targets"][0]["mode"] == "repairable"
        assert client.post("/api/demo/demo-app/fault").status_code == 200
        response = client.post("/api/diagnoses", json={"target_id": "demo-app"})
        assert response.status_code == 202
        tid = response.json()["thread_id"]
        state = client.get(f"/api/tickets/{tid}").json()
        assert state["waiting_approval"]
        events = client.get(f"/api/tickets/{tid}/events")
        assert events.headers["content-type"].startswith("text/event-stream")
        assert all(f"event: {kind}" in events.text for kind in ["node", "evidence", "settled", "idle"])
        cursor = max(int(line[4:]) for line in events.text.splitlines() if line.startswith("id: "))
        assert "event: node" not in client.get(f"/api/tickets/{tid}/events", headers={"Last-Event-ID": str(cursor)}).text
        wrong = {**decision(state), "action_id": "wrong"}
        assert client.post(f"/api/tickets/{tid}/approval", json=wrong).status_code == 409
        result = client.post(f"/api/tickets/{tid}/approval", json=decision(state))
        assert result.status_code == 200 and result.json()["verification"]["ok"]
        assert client.post(f"/api/tickets/{tid}/approval", json=decision(state)).status_code == 409
        resumed = client.get(f"/api/tickets/{tid}/events", headers={"Last-Event-ID": str(cursor)})
        assert "execute_action" in resumed.text and "verify_recovery" in resumed.text
        assert len(client.get(f"/api/tickets/{tid}/history").json()) > 5
        assert client.get("/api/tickets").json()[0]["status"] == "done"


def test_reject_validation_and_local_origin(engine):
    with TestClient(create_app(demo=True, engine=engine), base_url="http://localhost") as client:
        assert client.post("/api/diagnoses", json={"target_id": "unknown"}).status_code == 409
        assert client.post("/api/diagnoses", json={"target_id": "demo-app", "url": "http://evil"}).status_code == 422
        assert client.post("/api/watcher", json={"enabled": True}, headers={"Origin": "https://evil.example"}).status_code == 403
        assert client.get("/", headers={"Host": "evil.example"}).status_code == 400
        client.post("/api/demo/demo-app/fault")
        tid = client.post("/api/diagnoses", json={"target_id": "demo-app", "issue": "为什么退出？"}).json()["thread_id"]
        state = client.get(f"/api/tickets/{tid}").json()
        assert client.post(f"/api/tickets/{tid}/approval", json=decision(state, "reject")).json()["stop_reason"] == "rejected"
        assert engine.ledger.records() == []


def test_api_watcher_cooldown_survives_recreation(engine):
    with TestClient(create_app(demo=True, engine=engine), base_url="http://localhost") as client:
        assert client.post("/api/inspect").json()["created"] == []
        client.post("/api/demo/demo-app/fault")
        assert len(client.post("/api/inspect").json()["created"]) == 1
        assert client.post("/api/inspect").json()["created"] == []
        assert Watcher(engine).tick() == []
        assert client.post("/api/watcher", json={"enabled": True}).json() == {"enabled": True}
        assert Watcher(engine).enabled
        assert client.post("/api/watcher", json={"enabled": False}).json() == {"enabled": False}
        assert not Watcher(engine).enabled


def test_automatic_watcher_obeys_switch(engine):
    engine.tools.adapter.fault("opsrun-demo-app")
    watcher = Watcher(engine)
    watcher.set_enabled(True)
    async def exercise():
        task = asyncio.create_task(watcher.run())
        try:
            for _ in range(100):
                if engine.store.tickets():
                    break
                await asyncio.sleep(0.02)
        finally:
            watcher.stop.set()
            await task
    asyncio.run(exercise())
    assert len(engine.store.tickets()) == 1
    assert engine.store.tickets()[0]["status"] == "waiting_approval"


def test_non_demo_has_no_fault_endpoint(engine):
    with TestClient(create_app(engine=engine), base_url="http://localhost") as client:
        assert client.post("/api/demo/demo-app/fault").status_code == 404
