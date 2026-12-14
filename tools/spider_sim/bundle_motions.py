"""Bundle the complete experiment and exact bank evidence with SHA256 checksums."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import zipfile


def digest(data):
    return hashlib.sha256(data).hexdigest()


def bundle(stem, runs, output):
    stem = Path(stem)
    if stem.suffix in (".mb01", ".mb"):
        stem = stem.with_suffix("")
    qualification = Path(str(stem) + ".qualification.json")
    report = json.loads(qualification.read_text())
    files = {"bank/qualification.json": qualification.read_bytes()}
    if report.get("exported") is True:
        if report.get("passed") is not True:
            raise ValueError("An exported bank cannot have a failed qualification receipt")
        artifact = Path(str(stem) + ".mb01").read_bytes()
        if digest(artifact) != report["artifact_sha256"]:
            raise ValueError("Bank bytes do not match the qualification receipt")
        files["bank/motions.mb01"] = artifact
        files["bank/programs.json"] = Path(str(stem) + ".json").read_bytes()
        for suffix in (".request.json", ".jsonl"):
            path = Path(str(stem) + suffix)
            if path.exists():
                files["bank/motions" + suffix] = path.read_bytes()
    else:
        # A stale earlier successful bank must never travel with a new failure.
        files["bank/unqualified-candidate.json"] = Path(str(stem) + ".candidate.json").read_bytes()
    page = Path(str(stem) + ".html")
    if page.exists():
        files["motion-report.html"] = page.read_bytes()
    for i, run in enumerate(map(Path, runs), 1):
        for pattern in ("skills-config.json", "skills-state.json", "maneuvers.json",
                        "round-*.json", "initial-diagnostics.json"):
            for path in sorted(run.glob(pattern)):
                files[f"training/{i}-{run.name}/{path.name}"] = path.read_bytes()
    try:
        revision = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=Path(__file__).resolve().parent,
            text=True, stderr=subprocess.DEVNULL).strip()
    except subprocess.CalledProcessError:
        revision = None
    manifest = {"schema": 1, "source_revision": revision,
                "qualification_passed": report.get("passed") is True,
                "complete_motion_set": report.get("coverage", {}).get("complete_motion_set") is True,
                "hardware_status": report.get("hardware_status", "unverified"),
                "files": {name: {"bytes": len(data), "sha256": digest(data)}
                          for name, data in files.items()}}
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
        archive.writestr("manifest.json", json.dumps(manifest, indent=2) + "\n")
    return {"path": str(output), "bytes": output.stat().st_size,
            "sha256": digest(output.read_bytes()), "files": len(files),
            "qualification_passed": manifest["qualification_passed"]}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("bank", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--runs", type=Path, nargs="+", required=True)
    args = p.parse_args()
    print(json.dumps(bundle(args.bank, args.runs, args.output), indent=2))


if __name__ == "__main__":
    main()
