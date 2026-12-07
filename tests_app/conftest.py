import pytest

from opsrun_app.config import demo_settings
from opsrun_app.docker_adapter import DemoAdapter
from opsrun_app.graph import Engine
from opsrun_app.llm import DemoLLM
from opsrun_app.tools import Tools


@pytest.fixture
def engine(tmp_path):
    settings = demo_settings()
    adapter = DemoAdapter(tmp_path / "demo.sqlite")
    tools = Tools(settings, adapter)
    tools.get_host_resources = lambda: {"disk_percent": 20, "docker_disk_percent": 30, "memory_percent": 40, "load_average": [0, 0, 0]}
    value = Engine(settings, tools, tmp_path / "data", DemoLLM(), verification_interval=0)
    yield value
    try:
        value.close()
    except Exception:
        pass


def stopped(engine):
    engine.tools.adapter.fault("opsrun-demo-app")
    return engine.diagnose("demo-app")


def decision(state, choice="approve"):
    request = state["pending_action"]
    return {"action_id": request["action_id"], "request_sha256": request["request_sha256"], "decision": choice}
