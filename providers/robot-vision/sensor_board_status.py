"""Merge the primary and rear receivers' authenticated observations in one status file."""
import fcntl
import json
import logging
import time


def read_object(path):
    try:
        value = json.loads(path.read_text())
    except (FileNotFoundError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


class SensorBoardStatus:
    def __init__(self, directory, *, camera_enabled=True):
        self.path = directory / "sensor-push-status.json"
        self.boards = {}
        sources = [("sensor-push.json", "front")]
        config = read_object(directory / "config.json")
        if camera_enabled and config.get("hardware_revision") != "rover-c3-gimbal-v1":
            sources.append(("rear-sensor-push.json", "rear"))
        for filename, default_role in sources:
            config = read_object(directory / filename)
            identity = config.get("receiver_id")
            if isinstance(identity, str) and identity:
                self.boards[identity] = config.get("camera_role", default_role) if camera_enabled else None
        self.observed = {}

    def observe(self, receiver_id):
        if receiver_id in self.boards:
            self.observed[receiver_id] = time.time()

    def write(self, observed, metrics=None):
        # The primary process and rear thread can publish in either order.
        # Lock a stable inode, then atomically replace the reader-visible JSON.
        with self.path.with_suffix(".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            previous = read_object(self.path)
            saved = previous.get("boards", {})
            data = dict(previous if metrics is None else metrics)
            boards = {}
            for identity, role in self.boards.items():
                last_seen = saved.get(identity, {}).get("last_seen_at")
                current = observed.get(identity)
                if current is not None and (last_seen is None or current > last_seen):
                    last_seen = current
                boards[identity] = {"camera_role": role, "last_seen_at": last_seen}
            data["boards"] = boards
            temporary = self.path.with_suffix(".new")
            temporary.write_text(json.dumps(data))
            temporary.replace(self.path)
            return data

    async def flush_changes(self, previous):
        import asyncio
        observed = self.observed.copy()
        if observed != previous:
            try:
                await asyncio.to_thread(self.write, observed)
            except OSError:
                logging.getLogger(__name__).exception("Sensor board diagnostics unavailable")
            else:
                return observed
        return previous
