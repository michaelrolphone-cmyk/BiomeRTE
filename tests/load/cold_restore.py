"""Reproduce the observed Pi checkpoint shape on temporary storage."""
import argparse
import hashlib
import json
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from biomerte.checkpoint_chunks import BLOCK_BYTES, STATE_FORMAT, canonical, describe_shard

SHARDS, ROWS, BYTES, LARGE_SHARDS = 4217, 75852, 202643860, 348


def make_fixture(directory):
    chunks = directory / "blocks"
    chunks.mkdir()
    wanted = [list(range(256)) for _ in range(16)] + [list(range(121))]
    descriptors = []
    right = BYTES
    for kind_number, buckets in enumerate(wanted):
        groups = {prefix: [] for prefix in buckets}
        left = sum(18 if len(descriptors) + i < ROWS - SHARDS * 17 else 17 for i in buckets)
        ordinal = 0
        while left:
            key = f"fixture-{ordinal:07x}"
            ordinal += 1
            prefix = int(hashlib.sha256(key.encode()).hexdigest()[:2], 16)
            if prefix in groups and len(groups[prefix]) < (18 if len(descriptors) + prefix < ROWS - SHARDS * 17 else 17):
                groups[prefix].append(key)
                left -= 1
        for prefix in buckets:
            count = len(descriptors)
            target = 280000 if count < LARGE_SHARDS else right // (SHARDS - count)
            kind = f"fixture_{kind_number:02}"
            rows = [[kind, key, {"state": "done", "sample": [1.0, False, None], "value": ""}]
                    for key in groups[prefix]]
            extra = target - len(canonical(rows))
            each, rest = divmod(extra, len(rows))
            for i, row in enumerate(rows):
                row[2]["value"] = "x" * (each + int(i < rest))
            raw = canonical(rows)
            assert len(raw) == target
            descriptor = describe_shard(kind, f"{prefix:02x}", raw)
            descriptors.append(descriptor)
            for i, block in enumerate(descriptor["blocks"]):
                (chunks / block["digest"]).write_bytes(raw[i * BLOCK_BYTES:(i + 1) * BLOCK_BYTES])
            right -= target
    assert right == 0
    assert sum(len(s["blocks"]) for s in descriptors) == 4565
    state = {"format": STATE_FORMAT, "authority": "fixture", "site": "fixture", "shards": descriptors}
    (directory / "packet.json").write_bytes(canonical({"payload": {"state": state}}))
    private = directory / "private"
    private.mkdir()
    (private / "node.key").write_text("fixture")
    (private / "node.json").write_text("{}")


BENCHMARK = """
import json, pathlib, sqlite3, sys, time
sys.path.insert(0, sys.argv[1])
from biomerte.checkpoint_chunks import ChunkStore
from biomerte.service_daemon import restore_state
root, home, label = pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3]), sys.argv[4]
config = dict(authority_kind='controller', authority_id='fixture', site='fixture', service_id='fixture')
packet = json.loads((root/'packet.json').read_bytes())
store = ChunkStore(str(root/'blocks'))
seen = 0
def read(digest):
    global seen
    seen += 1
    return store.get(digest)
if label == 'single_local_edit':
    with sqlite3.connect(home/'site.sqlite') as db:
        db.execute("UPDATE records SET value='false' WHERE rowid=(SELECT min(rowid) FROM records)")
start=time.perf_counter()
restore_state(str(home),str(root/'private'),packet,config,read)
elapsed=time.perf_counter()-start
with sqlite3.connect(home/'site.sqlite') as db:
    assert db.execute('SELECT COUNT(*) FROM records').fetchone()[0] == 75852
    assert db.execute("SELECT EXISTS(SELECT 1 FROM records WHERE value='false')").fetchone()[0] == 0
print(json.dumps(dict(stage=label,elapsed_s=round(elapsed,3),blocks_read=seen)))
"""


def measure(source, root, home, label):
    answer = subprocess.check_output([sys.executable, "-c", BENCHMARK, str(source.resolve()),
                                      str(root), str(home), label], text=True)
    return json.loads(answer)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference-source", type=pathlib.Path, required=True)
    parser.add_argument("--out", type=pathlib.Path, required=True)
    args = parser.parse_args()
    report = dict(format="pi-shape-cold-restore/1", environment="isolated synthetic checkpoint",
                  shards=SHARDS, rows=ROWS, bytes=BYTES, blocks=4565, samples={})
    with tempfile.TemporaryDirectory(prefix="biome-restore-shape-") as d:
        root = pathlib.Path(d)
        make_fixture(root)
        for tag, source in (("reference", args.reference_source), ("candidate", ROOT)):
            home = root / tag
            report["samples"][tag] = [measure(source, root, home, label) for label in
                                      ("empty", "identical", "single_local_edit")]
        report["samples"]["legacy_upgrade"] = measure(ROOT, root, root / "reference", "populated_without_baseline")
    args.out.write_text(json.dumps(report, indent=2) + "\n")
