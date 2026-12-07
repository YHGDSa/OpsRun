import os
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

ACTIONS = {"start_container", "restart_container"}


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Probe(StrictModel):
    type: Literal["http", "tcp", "none"] = "none"
    url: str | None = None
    host: str | None = None
    port: int | None = Field(None, ge=1, le=65535)
    expected_status: int = Field(200, ge=100, le=599)
    timeout_seconds: float = Field(3, gt=0, le=5)

    @model_validator(mode="after")
    def endpoint(self):
        if self.type == "http":
            u = urlsplit(self.url or "")
            if u.scheme not in {"http", "https"} or not u.hostname or u.username or u.password or u.fragment:
                raise ValueError("Invalid registered HTTP endpoint")
        if self.type == "tcp" and (not self.host or not self.port):
            raise ValueError("TCP probe requires host and port")
        return self


class Target(StrictModel):
    id: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}$")
    display_name: str = ""
    container_name: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}$")
    mode: Literal["readonly", "repairable"] = "readonly"
    allowed_actions: list[Literal["start_container", "restart_container"]] = Field(default_factory=list)
    probe: Probe = Field(default_factory=Probe)
    runbook_tags: list[str] = Field(default_factory=list)


class Host(StrictModel):
    name: str = "localhost"
    docker_socket: str = "unix:///var/run/docker.sock"
    runbooks_dir: str = "./runbooks"
    docker_data_dir: str = "/var/lib/docker"


class WatcherConfig(StrictModel):
    enabled: bool = False
    interval_seconds: float = Field(120, ge=1)
    cooldown_seconds: float = Field(900, ge=1)


class Settings(StrictModel):
    host: Host = Field(default_factory=Host)
    watcher: WatcherConfig = Field(default_factory=WatcherConfig)
    targets: list[Target]
    approval_ttl_seconds: int = Field(1800, ge=1, le=1800)
    max_llm_calls: int = Field(8, ge=1, le=8)
    max_round_llm_calls: int | None = Field(None, ge=1, le=1000)
    llm_model: str = Field("deepseek-flash", min_length=1, max_length=120)
    llm_disable_thinking: bool = True
    key_file: str | None = None

    @model_validator(mode="after")
    def unique(self):
        if len({t.id for t in self.targets}) != len(self.targets) or len({t.container_name for t in self.targets}) != len(self.targets):
            raise ValueError("Duplicate target or container")
        return self

    def target(self, target_id: str) -> Target:
        for target in self.targets:
            if target.id == target_id:
                return target
        raise ValueError("Unregistered target")


def load_config(path: str | Path) -> Settings:
    path = Path(path).resolve()
    settings = Settings.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    settings.host.runbooks_dir = str((path.parent / settings.host.runbooks_dir).resolve())
    if settings.key_file:
        # Preserve symlinks so DeepSeekClient's O_NOFOLLOW check still rejects them.
        key_path = Path(settings.key_file)
        if not key_path.is_absolute():
            key_path = path.parent / key_path
        settings.key_file = os.path.normpath(str(key_path))
    return settings


def demo_settings() -> Settings:
    return Settings(targets=[Target(id="demo-app", display_name="Demo Web App", container_name="opsrun-demo-app",
                                   mode="repairable", allowed_actions=sorted(ACTIONS),
                                   probe=Probe(type="http", url="http://127.0.0.1:18080/health"))],
                    host=Host(runbooks_dir=str(Path(__file__).parent / "demo_runbooks")))
