import asyncio


class Watcher:
    def __init__(self, engine):
        self.engine = engine
        self.stop = asyncio.Event()

    @property
    def enabled(self):
        return self.engine.store.watcher_enabled(self.engine.settings.watcher.enabled)

    def set_enabled(self, enabled):
        self.engine.store.set_watcher(enabled)

    def tick(self):
        created = []
        for target in self.engine.settings.targets:
            try:
                inspect = self.engine.tools.inspect_container(target.id)
                probe = self.engine.tools.probe_endpoint(target.id)
                host = self.engine.tools.get_host_resources()
                abnormal = (not inspect["running"] or inspect["health"] not in {"none", "healthy"}
                            or not probe["ok"] or max(host.get("disk_percent") or 0, host.get("docker_disk_percent") or 0) >= 95)
            except Exception:
                abnormal = True
            if abnormal and self.engine.store.claim_alert(target.id, self.engine.settings.watcher.cooldown_seconds):
                result = self.engine.diagnose(target.id, "巡检")
                created.append(result["thread_id"])
        return created

    async def run(self):
        while not self.stop.is_set():
            if self.enabled:
                try:
                    await asyncio.to_thread(self.tick)
                except Exception:
                    # Do not kill scheduling or log raw service/credential errors.
                    pass
            try:
                await asyncio.wait_for(self.stop.wait(), timeout=self.engine.settings.watcher.interval_seconds)
            except asyncio.TimeoutError:
                pass
