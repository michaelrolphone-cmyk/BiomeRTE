"""Create missing public BPMN settings while preserving the site's chosen values."""
import argparse
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))

from biomerte.configuration_client import ConfigurationClient, ConfigurationError


def seed_defaults(reader, writer, defaults):
    results = []
    for entry in defaults:
        ns, key = entry["namespace"], entry["key"]
        try:
            writer.put(ns, key, entry["value"], visibility="public", create_only=True)
            outcome = "created"
        except ConfigurationError as error:
            if error.status != 412:
                raise
            outcome = "existing"
        # Read through the same public view available to a workflow. A private
        # collision is a commissioning error and must never be declassified.
        try:
            record = reader.get(ns, key)
        except ConfigurationError as error:
            raise ConfigurationError(f"Model setting {ns}/{key} is unavailable to public readers",
                                     error.status) from None
        if record.get("visibility") != "public":
            raise ConfigurationError(f"Model setting {ns}/{key} must be public")
        results.append({"namespace": ns, "key": key, "status": outcome})
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--ca-file")
    parser.add_argument("--key-file", required=True, help="Configuration writer key file")
    args = parser.parse_args()
    try:
        reader = ConfigurationClient(args.url, ca_file=args.ca_file)
        writer = ConfigurationClient(args.url, ca_file=args.ca_file, key_file=args.key_file)
        defaults = json.loads((HERE / "configuration-defaults.json").read_bytes())
        print(json.dumps(seed_defaults(reader, writer, defaults)))
    except ConfigurationError as error:
        parser.exit(1, str(error) + "\n")


if __name__ == "__main__":
    main()
