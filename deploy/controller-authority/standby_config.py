"""Prepare private deployment inputs for a controller's unattended standby."""
import argparse
import json
import os
from pathlib import Path
from pathlib import PurePosixPath
import shutil
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from biomerte.docker_services import revision, validate_manifest
from biomerte.service_adapters import resolve_mounts

TARGET = "/controller-standby"


def prepare(service, manifest, settings, *, source=None, volume=None):
    """Bind one physical store to both the helper and grant-owned child."""
    validate_manifest(manifest)
    service_id = manifest["id"]
    authority = manifest.get("authority") or {}
    if (service.get("authority_kind") != "controller" or authority.get("kind") != "controller"
            or service.get("service_id") != service_id or not service.get("authority_id")
            or authority.get("id") != service["authority_id"]):
        raise ValueError("The service and manifest must describe the same enrolled controller")
    if set(settings) - {"bindings", "adapters", "port_overrides"}:
        raise ValueError("Expected supervisor host settings")
    if (source is None) == (volume is None):
        raise ValueError("Specify one private Docker volume or existing bind directory")
    if source is not None and (source == "/" or str(PurePosixPath(source)) != source
                               or not PurePosixPath(source).is_absolute() or ".." in PurePosixPath(source).parts):
        raise ValueError("Private bind source must be an absolute normalized directory")
    if service.get("controller_standby_root", TARGET) != TARGET:
        raise ValueError("Existing controller standby uses a different mount")
    for field in ("authority_home", "private_dir", "checkpoint_db"):
        path = PurePosixPath(service[field])
        if path == PurePosixPath(TARGET) or PurePosixPath(TARGET) in path.parents:
            raise ValueError("Standby mount would cover the enrolled controller's files")

    name = service_id + "-standby"
    mount = dict(binding=name, target=TARGET, role="state", read_only=False)
    local = dict(role="state", service_id=service_id, **({"source": source} if source is not None else {"volume": volume}))
    mounts = list(manifest.get("mounts", []))
    for item in mounts:
        existing = PurePosixPath(item["target"])
        if item == mount:
            continue
        if (item.get("binding") == name or existing == PurePosixPath(TARGET) or
                PurePosixPath(TARGET) in existing.parents or existing in PurePosixPath(TARGET).parents):
            raise ValueError("Standby mount conflicts with an existing service mount")
    if mount not in mounts:
        mounts.append(mount)
    bindings = dict(settings.get("bindings", {}))
    if name in bindings and bindings[name] != local:
        raise ValueError("Existing standby binding belongs to a different store")
    source_key = "source" if source is not None else "volume"
    if any(key != name and value.get(source_key) == local[source_key] for key, value in bindings.items()):
        raise ValueError("Standby must have its own private storage binding")
    bindings[name] = local
    updated = dict(manifest, mounts=mounts)
    updated["revision"] = revision(updated)
    validate_manifest(updated)
    # Use the same resolver as the supervisor, including its volume-name and
    # writable state checks. A host-settings fragment need only add this binding.
    resolved = resolve_mounts(dict(updated, mounts=[mount]), bindings)[0]
    helper_mount = dict(Type="bind" if source is not None else "volume",
                        Source=resolved["source"], Target=TARGET, ReadOnly=False)
    return {"manifest.json": updated, "service.json": dict(service, controller_standby_root=TARGET),
            "host-settings.json": dict(settings, bindings=bindings), "helper-mount.json": helper_mount}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--service-config", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--host-settings", type=Path)
    parser.add_argument("--output-parent", type=Path, required=True)
    store = parser.add_mutually_exclusive_group(required=True)
    store.add_argument("--source", help="Existing private bind directory on the Docker host")
    store.add_argument("--volume", help="Existing private Docker volume on the host")
    args = parser.parse_args()
    result = prepare(json.loads(args.service_config.read_bytes()), json.loads(args.manifest.read_bytes()),
                     json.loads(args.host_settings.read_bytes()) if args.host_settings else {},
                     source=args.source, volume=args.volume)
    folder = Path(tempfile.mkdtemp(prefix="controller-standby-", dir=args.output_parent))
    try:
        for name, value in result.items():
            with os.fdopen(os.open(folder / name, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as out:
                json.dump(value, out, indent=2, sort_keys=True)
                out.write("\n")
    except BaseException:
        shutil.rmtree(folder)
        raise
    print(folder)


if __name__ == "__main__":
    main()
