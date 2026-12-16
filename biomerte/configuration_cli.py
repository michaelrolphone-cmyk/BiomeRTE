"""Manage namespaced configuration without putting bearer keys or values in argv."""

import argparse
import json
import os
from pathlib import Path
import sys

from .configuration_client import ConfigurationClient, ConfigurationError


def write_private(path, value):
    data = json.dumps(value, allow_nan=False, ensure_ascii=False) + "\n"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(data)


def handle_envelope(args):
    from .configuration_envelope import seal_request, open_response

    token = Path(args.key_file).read_text("ascii").strip()
    if args.action == "seal-request":
        request, nonce = seal_request(token, args.namespace, args.key)
        write_private(args.context, {"namespace": args.namespace, "key": args.key, "nonce": nonce})
        print(json.dumps(request))
        return
    context = json.loads(args.context.read_bytes())
    response = json.loads(args.file.read_bytes() if args.file else sys.stdin.read())
    if isinstance(response, dict) and "state" in response:
        if response["state"] != "succeeded":
            raise ConfigurationError("The protected configuration command has not succeeded")
        response = response["result"]["result"]
    record = open_response(token, response, context["namespace"], context["key"], context["nonce"])
    if record.get("error") == "not_found":
        raise ConfigurationError("Configuration entry unavailable to this reader")
    write_private(args.output, record["value"])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", help="HTTPS service origin")
    parser.add_argument("--ca-file", help="Site CA certificate for TLS")
    parser.add_argument("--key-file", help="File containing the bearer key")
    verbs = parser.add_subparsers(required=True, dest="action")

    listing = verbs.add_parser("list", help="List one page of namespaces or keys")
    listing.add_argument("namespace", nargs="?")
    listing.add_argument("--after")
    listing.add_argument("--limit", type=int, default=100)

    read = verbs.add_parser("get")
    read.add_argument("namespace")
    read.add_argument("key")
    read.add_argument("--output", type=Path, help="Create a private file for the JSON value")

    put = verbs.add_parser("put")
    put.add_argument("namespace")
    put.add_argument("key")
    put.add_argument("--file", type=Path, help="Read the value from this file (default stdin)")
    put.add_argument("--text", action="store_true", help="Read a UTF-8 string instead of parsing JSON")
    put.add_argument("--visibility", choices=("public", "protected"))
    put.add_argument("--create-only", action="store_true")
    put.add_argument("--declassify", action="store_true")

    delete = verbs.add_parser("delete")
    delete.add_argument("namespace")
    delete.add_argument("key")
    seal = verbs.add_parser("seal-request", help="Prepare inputs for config.protected.get:1")
    seal.add_argument("namespace")
    seal.add_argument("key")
    seal.add_argument("--context", type=Path, required=True, help="New private request context file")

    unseal = verbs.add_parser("open-response", help="Open a protected configuration capability result")
    unseal.add_argument("--context", type=Path, required=True, help="Private context created by seal-request")
    unseal.add_argument("--file", type=Path, help="Read encrypted result or full cap.status from file (default stdin)")
    unseal.add_argument("--output", type=Path, required=True, help="New private file for the decoded JSON value")
    args = parser.parse_args(argv)
    try:
        if args.action in ("seal-request", "open-response"):
            if not args.key_file:
                parser.error("Supply --key-file with the configuration reader key")
            try:
                handle_envelope(args)
            except ImportError:
                parser.exit(1, "The protected capability client requires the cryptography package\n")
            return 0
        if not args.url:
            parser.error("Supply --url for a direct HTTPS operation")
        client = ConfigurationClient(args.url, ca_file=args.ca_file, key_file=args.key_file)
        if args.action == "list":
            result = client.list(args.namespace, after=args.after, limit=args.limit)
        elif args.action == "put":
            raw = args.file.read_text("utf-8") if args.file else sys.stdin.read()
            value = raw if args.text else json.loads(raw)
            result = client.put(args.namespace, args.key, value, visibility=args.visibility,
                                create_only=args.create_only, declassify=args.declassify)
        elif args.action == "delete":
            result = client.delete(args.namespace, args.key)
        else:
            record = client.get(args.namespace, args.key)
            if args.output:
                write_private(args.output, record["value"])
                return 0
            if record["visibility"] != "public":
                raise ConfigurationError("Use --output to save protected JSON in a new private file")
            result = record["value"]
        print(json.dumps(result, allow_nan=False, ensure_ascii=False))
    except ConfigurationError as exc:
        parser.exit(1, str(exc) + "\n")
    except (KeyError, OSError, TypeError, ValueError, RecursionError):
        parser.exit(1, "Could not read or write the requested configuration data\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
