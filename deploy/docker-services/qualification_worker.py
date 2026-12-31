"""Run the deployed Linux/hostname qualification worker under one leased slot."""
import json
import os
from pathlib import Path
import platform
import sys
import time

# The image contains its signed HTTPS transport and its matching durable worker.
sys.path.insert(0, "/app")
from qualification import Remote
from biomerte.worker import Worker


class SlotRemote:
    realm = "site"

    def __init__(self, config):
        self.site = config["site"]
        self.node = config["provider"]
        self.lease = os.environ["BIOME_CAPABILITY_LEASE_ID"]
        self.generation = int(os.environ["BIOME_CAPABILITY_LEASE_GENERATION"])
        key = "/qualification/worker-machine.key"
        self.transport = Remote(dict(config, provider=config["machine_actor"], key=key))

    def call(self, operation, arguments, rid=None):
        if operation == "provider.poll":
            arguments = dict(arguments, lease=self.lease, generation=self.generation)
        return self.transport.call(operation, arguments, rid)


if __name__ == "__main__":
    if sys.argv[1:] == ["execute"]:
        print(json.dumps({"system": platform.system(), "container": platform.node()}))
    else:
        config = json.loads(Path("/qualification/machine-config.json").read_text())
        remote = SlotRemote(config)
        offer = dict(resource=config["resource"], contract=config["contract"],
                     argv=[sys.executable, __file__, "execute"])
        worker = Worker("/lease-tmp/custody.sqlite", remote, [offer])
        ready = Path("/lease-tmp/ready")
        while True:
            try:
                worker.once()
                ready.touch()
                time.sleep(0.4)
            except Exception as error:
                ready.unlink(missing_ok=True)
                print(type(error).__name__, str(error)[:300], file=sys.stderr, flush=True)
                time.sleep(2)
