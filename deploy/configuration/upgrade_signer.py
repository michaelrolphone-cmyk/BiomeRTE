"""Enroll a separate signer when upgrading a two-offer configuration provider."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from biomerte.identity import fingerprint, generate, openssl


def atomic_file(path, data, mode):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        pending = Path(f.name)
        try:
            f.write(data)
            f.flush()
            os.fchmod(f.fileno(), mode)
            os.fsync(f.fileno())
            os.replace(pending, path)
        finally:
            pending.unlink(missing_ok=True)


def upgrade(directory, activate=False, proof=None):
    private = directory / "private"
    runtime = directory / "runtime"
    with (private / "signer-upgrade.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        live = runtime / "provider.json"
        config = json.loads(live.read_bytes())
        if (config.get("actor", config["provider"]) != config["provider"]
                and config["key_file"] != "/config/signer.key"):
            raise ValueError("Expected the original two-offer signer or its staged replacement")
        runtime.chmod(0o755)
        try:
            key = runtime / "signer.key"
            if not key.exists():
                if activate:
                    raise ValueError("Stage and enroll a signer before activation")
                with tempfile.TemporaryDirectory(dir=private) as folder:
                    staged = Path(folder) / "new.key"
                    generate(str(staged))
                    staged.chmod(0o444)
                    os.replace(staged, key)
            pub = openssl(["pkey", "-pubout", "-in", str(key)])
            actor = fingerprint(pub.decode("ascii"))
            if actor == config["provider"]:
                raise ValueError("An upgrade requires a distinct signing key")
            candidate = dict(config, actor=actor, key_file="/config/signer.key")
            data = (json.dumps(candidate, indent=2) + "\n").encode("ascii")
            expected = dict(authentication="machine_key", actor=actor, provider=config["provider"])
            if activate:
                if proof != expected:
                    raise ValueError("The signed provider.auth_status receipt must match the staged key")
                if json.loads((runtime / "provider.next.json").read_bytes()) != candidate:
                    raise ValueError("Staged settings have changed; stage and verify once more")
                if config != candidate:
                    atomic_file(private / "provider.before-signer.json", live.read_bytes(), 0o600)
                    atomic_file(live, data, 0o444)
            else:
                atomic_file(runtime / "signer.pub", pub, 0o444)
                atomic_file(runtime / "provider.next.json", data, 0o444)
            fd = os.open(runtime, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
            return dict(provider=config["provider"], actor=actor, active=(activate or config == candidate))
        finally:
            runtime.chmod(0o555)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("stage", "activate"))
    parser.add_argument("--directory", type=Path, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    proof = json.load(sys.stdin) if args.command == "activate" else None
    print(json.dumps(upgrade(args.directory, args.command == "activate", proof)))


if __name__ == "__main__":
    main()
