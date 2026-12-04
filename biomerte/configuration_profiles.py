"""Import and load application settings for the stream router and portable Rover."""

import argparse
import json
from pathlib import Path
from urllib.parse import urlsplit

from .configuration_client import ConfigurationClient, ConfigurationError


# Only recognized application fields are candidates for anonymous publication.
# Unrecognized extensions and controller records may contain embedded credentials.
ROUTER_FIELDS = {
    "transport", "network_scope", "listen", "port", "control_ntp", "peer_status",
    "host_io_required", "host_io_config", "service_inspect_url", "controllers",
    "diagnostic_log", "device_routes", "certificate",
}
ROVER_FIELDS = {
    "state_mode", "controller_home", "identity_home", "state_dir", "controllers_file",
    "host_io_config", "controller_api", "allow_private_controller_http", "gateway",
    "public_stream_gateway", "router_url", "private_router_hosts", "resources",
    "vision_clock", "camera_light", "allow_private_device_http", "channels",
    "intent_ttl_ms", "port", "task", "navigation_state",
}
PROFILES = {"stream-router": ROUTER_FIELDS, "rover": ROVER_FIELDS}
OBJECT_FIELDS = {
    "resources": {"robot.vision.stream:1", "device.outputs.stream:1"},
    "vision_clock": {"resource", "host_id", "allow_legacy_host_monotonic"},
    "camera_light": {"device_id", "url"},
    "channels": {"forward", "reverse", "left", "right"},
}
URL_PATHS = {
    "controller_api": {"/v1/call"}, "router_url": {"", "/", "/api/stream"},
    "gateway": {"", "/"}, "public_stream_gateway": {"", "/"},
    "service_inspect_url": {"/stream/inspect"}, "url": {"/api/light"},
}


def ordinary_field(name, value):
    if name in OBJECT_FIELDS:
        return (isinstance(value, dict) and value.keys() <= OBJECT_FIELDS[name]
                and all(ordinary_field(k, v) for k, v in value.items()))
    if name in ("private_router_hosts", "controllers"):
        return isinstance(value, list) and all(isinstance(v, str) for v in value)
    if name in URL_PATHS:
        if not isinstance(value, str):
            return False
        try:
            parsed = urlsplit(value)
            return (parsed.scheme in ("https", "http", "wss", "ws") and bool(parsed.hostname)
                    and parsed.username is None and parsed.password is None
                    and not parsed.query and not parsed.fragment and parsed.path in URL_PATHS[name])
        except ValueError:
            return False
    if name in {"control_ntp", "peer_status", "host_io_required", "allow_private_controller_http",
                "allow_private_device_http", "allow_legacy_host_monotonic"}:
        return type(value) is bool
    if name in {"port", "intent_ttl_ms", "forward", "reverse", "left", "right"}:
        return type(value) is int
    return isinstance(value, str)


def profile_entries(service, config):
    if not isinstance(config, dict) or not config or "configuration_service" in config:
        raise ValueError("Expected an existing application configuration object")
    public, protected = {}, {}
    for name, value in config.items():
        group = public if name in PROFILES[service] and ordinary_field(name, value) else protected
        group[name] = value
    return [{"key": "settings", "value": public, "visibility": "public"},
            {"key": "credentials", "value": protected, "visibility": "protected"}]


def load_service_config(path, service):
    with open(path, encoding="utf-8") as source:
        config = json.load(source)
    if not isinstance(config, dict) or "configuration_service" not in config:
        return config
    bootstrap = config["configuration_service"]
    if (set(config) != {"configuration_service"} or not isinstance(bootstrap, dict)
            or not {"url", "key_file"} <= bootstrap.keys() <= {"url", "key_file", "ca_file", "namespace"}):
        raise ConfigurationError("Invalid configuration service bootstrap")
    for field in ("key_file", "ca_file"):
        if field in bootstrap and (not isinstance(bootstrap[field], str)
                                   or not Path(bootstrap[field]).is_absolute()):
            raise ConfigurationError("Configuration credential and CA paths must be absolute")
    client = ConfigurationClient(bootstrap["url"], ca_file=bootstrap.get("ca_file"),
                                 key_file=bootstrap["key_file"])
    namespace = bootstrap.get("namespace", service)
    if not isinstance(namespace, str) or not namespace:
        raise ConfigurationError("Invalid configuration service namespace")
    entries = client.get_many(namespace, ["settings", "credentials"])["entries"]
    records = {entry["key"]: entry for entry in entries}
    if (set(records) != {"settings", "credentials"}
            or records["settings"]["visibility"] != "public"
            or records["credentials"]["visibility"] != "protected"):
        raise ConfigurationError("Configuration profile is incomplete or has incorrect visibility")
    public, protected = records["settings"]["value"], records["credentials"]["value"]
    if not isinstance(public, dict) or not isinstance(protected, dict) or public.keys() & protected.keys():
        raise ConfigurationError("Configuration profile fields must be distinct objects")
    return {**public, **protected}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    migrate = commands.add_parser("import", help="Atomically create a profile from existing JSON")
    migrate.add_argument("service", choices=sorted(PROFILES))
    migrate.add_argument("source", type=Path)
    migrate.add_argument("--url", required=True)
    migrate.add_argument("--key-file", required=True)
    migrate.add_argument("--ca-file")
    migrate.add_argument("--namespace", help="Defaults to the service name")
    args = parser.parse_args(argv)
    namespace = args.namespace or args.service
    try:
        with args.source.open(encoding="utf-8") as source:
            entries = profile_entries(args.service, json.load(source))
        client = ConfigurationClient(args.url, key_file=args.key_file, ca_file=args.ca_file)
        client.put_many(namespace, entries, create_only=True)
    except (OSError, ValueError, ConfigurationError) as error:
        status = getattr(error, "status", None)
        reason = f" (HTTP {status})" if status else ""
        parser.exit(1, f"Configuration import failed{reason}.\n")
    print(json.dumps({"namespace": namespace, "imported": [entry["key"] for entry in entries]}))


if __name__ == "__main__":
    main()
