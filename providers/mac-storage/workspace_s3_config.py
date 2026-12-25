"""Private client configuration and the provider-side S3 capabilities."""

import configparser
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit, urlunsplit

import volumes

PORT = 9473
REGION = "us-east-1"
PROFILE = "biome"
FILE = "s3.credentials"


def install_credentials():
    path = volumes.BASE / FILE
    if not path.exists():
        with tempfile.NamedTemporaryFile(mode="w", dir=volumes.BASE, delete=False) as out:
            stage = Path(out.name)
            out.write(
                f"[{PROFILE}]\naws_access_key_id = BIOME{secrets.token_hex(10).upper()}\n"
                f"aws_secret_access_key = {secrets.token_urlsafe(40)}\n"
            )
            out.flush()
            os.fsync(out.fileno())
        try:
            try:
                os.link(stage, path)
            except FileExistsError:
                pass
        finally:
            stage.unlink()
    return credentials()


def credentials():
    path = volumes.BASE / FILE
    if path.is_symlink() or path.stat().st_mode & 0o077:
        raise ValueError("S3 credentials require a private file")
    profile = configparser.ConfigParser(interpolation=None)
    profile.read(path)
    return profile[PROFILE]["aws_access_key_id"], profile[PROFILE]["aws_secret_access_key"]


def settings():
    cfg = json.loads((volumes.BASE / "s3.json").read_text())
    # SigV4 SDKs sign the lowercase DNS authority. Use the same spelling in
    # the advertised URL so curl and other consumers send that Host verbatim.
    for route in ("lan", "gateway"):
        parts = urlsplit(cfg[route])
        # Earlier installations advertised /s3. Native drive clients need an
        # origin endpoint and existing /s3 requests remain valid on the server.
        path = "" if parts.path in ("/s3", "/s3/") else parts.path
        cfg[route] = urlunsplit(parts._replace(netloc=parts.netloc.lower(), path=path))
    return cfg


def definitions():
    base = "Use a path-style S3 client, AWS Signature Version 4, and the workspace resource. Each bucket shares its namespace with storage.file.*:2."
    yield (
        "s3_endpoint",
        "storage.s3.endpoint",
        1,
        {},
        "Get workspace S3 client endpoints, region and volume capacity.",
        dict(
            before=base,
            example_inputs={},
            parameters={},
            read_result="Read result.result for LAN and Heroku endpoint URLs.",
        ),
    )
    yield (
        "s3_presign",
        "storage.s3.presign",
        1,
        {"operation": "str", "bucket": "str?", "key": "str?", "route": "str?", "expires_s": "int?"},
        "Authorize a time-limited S3 request to the selected workspace.",
        dict(
            before=base,
            example_inputs={
                "operation": "get_object",
                "bucket": "project-demo",
                "key": "example.bin",
                "route": "gateway",
                "expires_s": 300,
            },
            parameters={
                "operation": "list_buckets, list_objects_v2, head_bucket, create_bucket, delete_bucket, get_object, head_object, put_object or delete_object",
                "bucket": "Required except list_buckets",
                "key": "Object key for object operations",
                "route": "lan or gateway (default)",
                "expires_s": "1–3600 seconds; default 300",
            },
            read_result="Use the returned method and signed URL. Treat the URL as a temporary credential.",
        ),
    )


def available():
    try:
        with socket.create_connection(("127.0.0.1", settings()["port"]), timeout=0.3):
            return True
    except (OSError, ValueError, KeyError):
        return False


def capability(op, inputs):
    try:
        cfg = settings()
        with socket.create_connection(("127.0.0.1", cfg["port"]), timeout=1):
            pass
        if op == "s3_endpoint":
            stat = os.statvfs(volumes.MOUNT)
            result = dict(
                lan=cfg["lan"],
                gateway=cfg["gateway"],
                region=REGION,
                addressing_style="path",
                signature_version="s3v4",
                reserved_bytes=volumes.WORKSPACE,
                available_bytes=stat.f_bavail * stat.f_frsize,
            )
        else:
            # The pre-existing storage worker keeps its original Python environment.
            command = [
                str(volumes.BASE / "s3-venv/bin/python"),
                str(Path(__file__).resolve()),
                "presign",
            ]
            response = subprocess.run(
                command, input=json.dumps(inputs), text=True, capture_output=True, timeout=10
            )
            if response.returncode:
                return {"ok": False, "error": "INVALID_S3_REQUEST"}
            result = json.loads(response.stdout)
        return {"ok": True, "result": result}
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        return {"ok": False, "error": "S3_SERVICE_UNAVAILABLE"}


METHODS = {
    "list_buckets": "GET",
    "list_objects_v2": "GET",
    "head_bucket": "HEAD",
    "create_bucket": "PUT",
    "delete_bucket": "DELETE",
    "get_object": "GET",
    "head_object": "HEAD",
    "put_object": "PUT",
    "delete_object": "DELETE",
}


def presign(inputs):
    import boto3
    from botocore.config import Config

    op = inputs["operation"]
    method = METHODS[op]
    route = inputs.get("route", "gateway")
    if route not in ("lan", "gateway"):
        raise ValueError("Invalid route")
    ttl = inputs.get("expires_s", 300)
    if type(ttl) is not int or not 1 <= ttl <= 3600:
        raise ValueError("Invalid expiry")
    params = {}
    if op != "list_buckets":
        params["Bucket"] = inputs["bucket"]
    if op.endswith("_object"):
        params["Key"] = inputs["key"]
    access, secret = credentials()
    client = boto3.client(
        "s3",
        endpoint_url=settings()[route],
        region_name=REGION,
        aws_access_key_id=access,
        aws_secret_access_key=secret,
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
    )
    return dict(
        method=method,
        url=client.generate_presigned_url(op, Params=params, ExpiresIn=ttl),
        expires_s=ttl,
    )


if __name__ == "__main__":
    print(json.dumps(presign(json.load(sys.stdin))))
