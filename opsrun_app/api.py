import argparse
import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .config import StrictModel, demo_settings, load_config
from .docker_adapter import DemoAdapter, DockerAdapter
from .graph import Engine, clean
from .llm import DeepSeekClient, DemoLLM
from .tools import Tools
from .watcher import Watcher


class DiagnosisRequest(StrictModel):
    target_id: str
    issue: str = Field("health check", max_length=2000)
    force_llm: bool = False


class ApprovalRequest(StrictModel):
    action_id: str
    request_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    decision: Literal["approve", "reject"]
    note: str = Field("", max_length=1000)


class ToggleRequest(StrictModel):
    enabled: bool


def create_app(*, demo=False, config_path="config/targets.yaml", data_dir="data/opsrun-app", engine=None):
    if engine is None:
        settings = demo_settings() if demo else load_config(config_path)
        data = Path(data_dir)
        data.mkdir(parents=True, exist_ok=True)
        adapter = DemoAdapter(data / "demo.sqlite") if demo else DockerAdapter(settings.host.docker_socket)
        engine = Engine(settings, Tools(settings, adapter), data, DemoLLM() if demo else None)
        if not demo and settings.key_file:
            engine.llm = DeepSeekClient(
                settings.key_file,
                model=settings.llm_model,
                disable_thinking=settings.llm_disable_thinking,
                store=engine.store,
                max_round_calls=settings.max_round_llm_calls,
            )
    watcher = Watcher(engine)

    @asynccontextmanager
    async def lifespan(app):
        # Pending approvals are recovered from the graph, never reconstructed from the index.
        for ticket in engine.store.tickets():
            if ticket["status"] in {"running", "queued"}:
                try:
                    state = engine.state(ticket["thread_id"])
                    status = "waiting_approval" if state["waiting_approval"] else ("interrupted" if state["next"] else "done")
                except ValueError:
                    status = "interrupted"
                engine.store.status(ticket["thread_id"], status)
        task = asyncio.create_task(watcher.run())
        yield
        watcher.stop.set()
        await task
        engine.close()

    app = FastAPI(title="OpsRun", lifespan=lifespan)
    app.state.engine, app.state.watcher = engine, watcher
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "[::1]"])

    @app.middleware("http")
    async def local_origin(request: Request, call_next):
        origin = request.headers.get("origin")
        if request.method not in {"GET", "HEAD", "OPTIONS"} and origin and origin != f"{request.url.scheme}://{request.headers.get('host')}":
            from fastapi.responses import JSONResponse
            return JSONResponse({"detail": "Cross-origin mutation rejected"}, status_code=403)
        return await call_next(request)

    @app.exception_handler(ValueError)
    async def rejected(request, exc):
        from fastapi.responses import JSONResponse
        return JSONResponse({"detail": "Request rejected: " + str(exc)}, status_code=409)

    @app.get("/")
    def home():
        return FileResponse(Path(__file__).parent / "web" / "index.html")

    @app.get("/api/targets")
    def targets():
        rows = []
        for target in engine.settings.targets:
            try:
                state = {"inspect": engine.tools.inspect_container(target.id), "probe": engine.tools.probe_endpoint(target.id)}
            except Exception:
                state = {"error": "Target unavailable"}
            rows.append({**target.model_dump(exclude={"probe"}), **clean(state)})
        return {"demo": demo, "targets": rows, "host": engine.tools.get_host_resources(), "watcher_enabled": watcher.enabled}

    @app.post("/api/diagnoses", status_code=202)
    def diagnose(body: DiagnosisRequest, background: BackgroundTasks):
        tid = engine.create(body.target_id, body.issue, body.force_llm)
        background.add_task(engine.run, tid, body.force_llm)
        return {"thread_id": tid}

    @app.get("/api/tickets")
    def tickets():
        return engine.store.tickets()

    @app.get("/api/tickets/{tid}")
    def ticket(tid: str):
        return engine.state(tid)

    @app.get("/api/tickets/{tid}/history")
    def history(tid: str):
        engine.state(tid)
        return engine.history(tid)

    @app.post("/api/tickets/{tid}/approval")
    def approval(tid: str, body: ApprovalRequest):
        return engine.resume(tid, body.model_dump())

    @app.get("/api/tickets/{tid}/events")
    async def events(tid: str, request: Request, after: int = 0, follow: bool = False, last_event_id: str | None = Header(None)):
        if not engine.store.ticket(tid):
            raise HTTPException(404, "Unknown ticket")
        try:
            cursor = max(0, after, int(last_event_id or 0))
        except ValueError:
            raise HTTPException(400, "Invalid SSE cursor") from None

        async def journal():
            position = cursor
            while not await request.is_disconnected():
                batch = await asyncio.to_thread(engine.store.events, tid, position)
                for event in batch:
                    position = event["id"]
                    yield f"id: {position}\nevent: {event['kind']}\ndata: {json.dumps(event['payload'], ensure_ascii=False)}\n\n"
                status = engine.store.ticket(tid)["status"]
                if not batch and (status in {"done", "error", "interrupted"} or (status == "waiting_approval" and not follow)):
                    yield f"event: idle\ndata: {json.dumps({'status': status})}\n\n"
                    break
                if not batch:
                    yield ": heartbeat\n\n"
                    await asyncio.sleep(0.2)

        return StreamingResponse(journal(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.get("/api/llm/usage")
    def llm_usage():
        summary = engine.store.llm_usage_summary()
        return {"model": engine.settings.llm_model, "limit": engine.settings.max_round_llm_calls, **summary}

    @app.post("/api/inspect")
    def inspect_now():
        return {"created": watcher.tick()}

    @app.post("/api/watcher")
    def toggle(body: ToggleRequest):
        watcher.set_enabled(body.enabled)
        return {"enabled": watcher.enabled}

    @app.post("/api/demo/{target_id}/fault")
    def demo_fault(target_id: str):
        if not demo:
            raise HTTPException(404, "Demo only")
        target = engine.settings.target(target_id)
        engine.tools.adapter.fault(target.container_name)
        return {"status": "exited", "demo": True}

    return app


def main():
    parser = argparse.ArgumentParser(description="OpsRun local console")
    parser.add_argument("--demo", action="store_true", help="Persistent local simulation; no Docker or paid model")
    parser.add_argument("--config", default="config/targets.yaml")
    parser.add_argument("--data-dir", default="data/opsrun-app")
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()
    import uvicorn
    uvicorn.run(create_app(demo=args.demo, config_path=args.config, data_dir=args.data_dir), host="127.0.0.1", port=args.port, access_log=False)


if __name__ == "__main__":
    main()
