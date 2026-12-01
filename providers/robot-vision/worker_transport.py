"""Reach the current ordinary worker dispatcher over its advertised private TLS endpoint."""
import hashlib
import hmac
import http.client
import json
import os
from pathlib import Path
import ssl
import tempfile
import threading
import time
from urllib.parse import urlsplit

OPERATIONS = frozenset(("provider.poll", "cap.fenced", "provider.claim", "provider.result"))
MAX_REPLY = 4 * 1024 * 1024


def route(value):
    if not isinstance(value, dict):
        return None
    try:
        from biomerte.checkpoint_peer import endpoint
        url, pin = value["url"], bytes.fromhex(value["cert_sha256"])
        if len(pin) != 32 or not url.endswith("/v1/provider"):
            return None
        return urlsplit(endpoint(url[:-len("/v1/provider")])), pin
    except (TypeError, KeyError, ValueError, AttributeError):
        return None


def post(target, envelope):
    address, pin = target
    # The exact enrolled certificate is the TLS trust anchor. Verify it before sending the request.
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    client = http.client.HTTPSConnection(address.hostname, address.port, timeout=.7, context=context)
    try:
        client.connect()
        actual = hashlib.sha256(client.sock.getpeercert(binary_form=True)).digest()
        if not hmac.compare_digest(actual, pin):
            raise ConnectionError("Worker authority TLS certificate changed")
        client.sock.settimeout(7)
        client.request("POST", "/v1/provider", json.dumps(envelope), {"Content-Type":"application/json"})
        response = client.getresponse()
        body = response.read(MAX_REPLY + 1)
        if len(body) > MAX_REPLY:
            raise ConnectionError("Worker authority reply exceeded its native limit")
        return response.status, json.loads(body)
    finally:
        client.close()


class WorkerTransport:
    def __init__(self, gateway, cfg):
        self.gateway, self.node, self.site = gateway, cfg["provider"], cfg["site"]
        self.path = Path(cfg["state"]) / "provider" / "worker-route.json" if cfg.get("state") else None
        self.lock = threading.Lock()
        self.target, self.retry_after = None, 0.
        if self.path is None:
            return
        try:
            saved = json.loads(self.path.read_text())
            if saved["scope"] == [self.site, self.node]:
                self.target = route(saved["endpoint"])
        except (KeyError, OSError, ValueError, TypeError):
            pass

    def observe(self, result):
        value = result.get("provider_worker_lan")
        target = route(value)
        with self.lock:
            if target == self.target:
                return
            self.target, self.retry_after = target, 0.
            if self.path is None:
                return
            # An unavailable cache never prevents serving through this authenticated response.
            try:
                if target is None:
                    self.path.unlink(missing_ok=True)
                else:
                    with tempfile.NamedTemporaryFile(mode="w", dir=self.path.parent, delete=False) as f:
                        json.dump({"scope":[self.site,self.node], "endpoint":value}, f)
                    os.replace(f.name, self.path)
            except OSError:
                pass

    def call(self, operation, args, rid):
        provider, gateway = self.node, self.gateway
        target = self.target
        if target is None or time.monotonic() < self.retry_after or not hasattr(gateway, "machine_identity"):
            return gateway.invoke_provider(operation, args, rid, "site", provider)
        identity = gateway.machine_identity(provider)
        if identity is None:
            return gateway.invoke_provider(operation, args, rid, "site", provider)
        site, actor, key = identity
        from biomerte.identity import sign
        body = dict(site=site, realm="site", id=rid, operation=operation, arguments=args)
        signed = dict(body, auth=dict(actor=actor, signature=sign(key, body)))
        try:
            status, response = post(target, signed)
        except (OSError, ValueError, http.client.HTTPException):
            status, response = 503, {}
        if status == 200 and "result" in response:
            return response["result"]
        if (operation == "cap.fenced" and status == 202 and response.get("durability") == "durability_pending"
                and response.get("request_id") == rid and isinstance(response.get("result"), dict)):
            # The next poll withholds this lease's work until its witness commits.
            return dict(response["result"], status=202, durability="durability_pending", request_id=rid)
        if status not in (202, 404, 408, 413, 429, 500, 502, 503, 504):
            raise gateway.ControllerOperationError(str(response.get("error", "Provider request rejected")),
                                                   {"status":status})
        # An ambiguous LAN reply can follow a committed effect. The same principal and signed
        # logical request must be used when the existing authority reconciles it over the relay.
        if status != 202:
            with self.lock:
                if self.target == target:
                    self.retry_after = time.monotonic() + 2.
        return gateway.invoke_machine(provider, operation, args, rid, identity)
