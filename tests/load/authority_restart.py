"""Measure restart indexing against the same durable database in fresh processes."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from biomerte.app import Application, initialize
from biomerte.controller_authority import ControllerAuthority
from biomerte.service_checkpoint import canonical


def phase(directory, name, count):
    node = initialize(directory, "restart-load")
    current = dict(service_id="site-controller", manifest_revision="test-1", worker_id="mac",
                   worker_incarnation="mac-1", boot_epoch="epoch-1", grant_token="test-grant")
    config = dict(authority_kind="controller", service_id=current["service_id"],
                  authority_id=node["node"], site=node["site"], controller_aliases=[])
    if name == "seed":
        (directory / "controller-authority.json").write_text(json.dumps({
            **config, "mode":"managed-authority", "format":1}))
    app = Application(directory, controller_runtime=config)
    store = app.stores["site"]
    kind = "restart_load"
    try:
        if name == "seed":
            def rows():
                for i in range(count):
                    key = f"row-{i}"
                    value = hashlib.sha256(key.encode()).hexdigest() * 128
                    yield kind, key, json.dumps(value)
            store.execute(lambda tx: tx.db.executemany("INSERT INTO records VALUES(?,?,?)", rows()))
        if name == "dirty":
            def change(tx):
                tx.put(kind, "row-7", "updated")
                tx.drop(kind, "row-21")
                tx.put(kind, "extra", "new")
            store.execute(change)

        begin = time.monotonic()
        owner = ControllerAuthority(app, config, current)
        indexed = time.monotonic()
        rebuilt_bytes = 0
        read = owner._read_shard

        def measure(*args):
            nonlocal rebuilt_bytes
            raw, n = read(*args)
            rebuilt_bytes += len(raw)
            return raw, n

        owner._read_shard = measure
        state = owner.snapshot()
        done = time.monotonic()
        fixture = [s for s in state["shards"] if s["kind"] == kind]
        return dict(phase=name, initialization_s=round(indexed-begin, 4),
                    snapshot_s=round(done-indexed, 4), total_s=round(done-begin, 4),
                    rebuilt_shards=owner.snapshot_reads, reconstructed_bytes=rebuilt_bytes,
                    fixture_bytes=sum(s["bytes"] for s in fixture),
                    fixture_digest=hashlib.sha256(canonical(fixture)).hexdigest(),
                    complete_state_digest=hashlib.sha256(canonical(state)).hexdigest())
    finally:
        for handle in app.stores.values():
            handle.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--records", type=int, default=24576)
    parser.add_argument("--work-dir", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--seed-source", type=Path, help="Seed the database with a preceding release")
    parser.add_argument("--phase", choices=["seed", "upgrade", "clean", "dirty", "settled"])
    args = parser.parse_args()
    if args.phase:
        print(json.dumps(phase(args.work_dir, args.phase, args.records)))
        return
    if not args.out or args.records < 22:
        parser.error("--out and at least 22 records are required")
    import biomerte
    source = Path(biomerte.__file__).resolve().parents[1]
    commit = subprocess.check_output(["git", "-C", str(source), "rev-parse", "HEAD"], text=True).strip()
    with tempfile.TemporaryDirectory(dir=args.work_dir) as directory:
        trials = []
        stages = ["seed", "clean", "dirty", "settled"]
        if args.seed_source:
            stages.insert(1, "upgrade")
        for name in stages:
            checkout = args.seed_source.resolve() if name == "seed" and args.seed_source else source
            output = subprocess.check_output([sys.executable, str(Path(__file__).resolve()),
                "--phase", name, "--work-dir", directory, "--records", str(args.records)],
                env=dict(os.environ, PYTHONPATH=str(checkout)), text=True)
            trials.append(json.loads(output))
    by_name = {trial["phase"]: trial for trial in trials}
    for stage in (["upgrade", "clean"] if args.seed_source else ["clean"]):
        assert by_name[stage]["complete_state_digest"] == by_name["seed"]["complete_state_digest"]
    assert by_name["clean"]["fixture_digest"] != by_name["dirty"]["fixture_digest"]
    assert by_name["dirty"]["complete_state_digest"] == by_name["settled"]["complete_state_digest"]
    report = dict(source_commit=commit, records=args.records, data_bytes_per_record=8192,
                  boundary="Authority initialization through complete checkpoint snapshot in a new process. "
                           "The OS file cache is retained. Timings exclude Application startup and witness transport.",
                  trials=trials)
    if args.seed_source:
        report["seed_source_commit"] = subprocess.check_output(
            ["git", "-C", str(args.seed_source), "rev-parse", "HEAD"], text=True).strip()
    args.out.write_text(json.dumps(report, indent=2)+"\n")


if __name__ == "__main__":
    main()
