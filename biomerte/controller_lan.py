"""Optional pinned-TLS listener for signed, snapshot-only controller queries."""
import hashlib
import ipaddress
import json
import pathlib
import ssl
import time
from urllib.parse import urlsplit

from aiohttp import web

from .checkpoint_peer import endpoint
from .managed_execution import hands_out_work, read_only, resource_key
from .store import Fault

WORKER_OPERATIONS = frozenset(("provider.poll", "cap.fenced", "provider.claim", "provider.result", "provider.stream_window.pulse"))


def listener(config):
    settings = config.get("controller_read_lan")
    if settings is None:
        return None
    if (config.get("authority_kind") != "controller" or not isinstance(settings, dict)
            or set(settings) - {"url", "cert_file", "key_file", "bind"}
            or not all(isinstance(settings.get(k), str) and settings[k] for k in ("url", "cert_file", "key_file"))):
        raise ValueError("Controller LAN reads require a private HTTPS origin and TLS certificate/key")
    origin = endpoint(settings["url"])
    url = urlsplit(origin)
    bind = ipaddress.ip_address(settings.get("bind", url.hostname))
    if not bind.is_private or bind.is_multicast:
        raise ValueError("Controller LAN bind must be a private interface or explicit wildcard")
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(settings["cert_file"], settings["key_file"])
    pem = pathlib.Path(settings["cert_file"]).read_text()
    leaf = pem[:pem.index("-----END CERTIFICATE-----") + len("-----END CERTIFICATE-----")]
    digest = hashlib.sha256(ssl.PEM_cert_to_DER_cert(leaf)).hexdigest()
    return str(bind), url.port or 443, ctx, {"url": origin + "/v1/call", "cert_sha256": digest}


async def start(daemon):
    address = listener(daemon.config)
    if address is None:
        return None
    host, port, tls, advertisement = address
    from .fresh_reads import LAN_CHANNEL, MAX_BYTES
    app = web.Application(client_max_size=32 * 1024 * 1024)
    async def read(request):
        def reply(value, status=200):
            return web.json_response(value, status=status, headers={"Cache-Control": "no-store"})
        if not request.secure or request.headers.get("Origin"):
            return reply({"error": "Private HTTPS required"}, 403)
        if request.path == '/v1/call':
            request = request.clone(client_max_size=64 * 1024)
        elif request.path == '/v1/sensor':
            request = request.clone(client_max_size=MAX_BYTES + 8192)
        try:
            envelope = await request.json()
        except (json.JSONDecodeError, UnicodeError):
            return reply({"error": "Invalid JSON envelope"}, 400)
        if not isinstance(envelope, dict) or not isinstance(envelope.get("auth"), dict):
            return reply({"error": "Signed site envelope required"}, 403)
        message = {"type": "call", "id": envelope.get("id"), "binding": daemon.binding, "envelope": envelope}
        if request.path == '/v1/sensor':
            if envelope.get('operation') not in ('provider.read.wait', 'provider.read.sample'):
                return reply({'error': 'Private signed sensor operation required'}, 403)
            message['sensor_channel'] = LAN_CHANNEL
        elif request.path == '/v1/provider':
            if envelope.get('operation') not in WORKER_OPERATIONS:
                return reply({'error':'Ordinary machine provider operation required'}, 403)
            message['worker_channel'] = True
        elif not read_only(message) or hands_out_work(message):
            return reply({"error": "Operation is outside the controller LAN read surface"}, 403)
        if daemon.transport.is_revoked(daemon.binding):
            return reply({"error": "Controller placement revoked"}, 503)
        band, key = daemon.authority_request_band(message), resource_key(message)
        admission = daemon.admission
        busy = admission.reserve(message, band, key)
        if busy:
            return reply({"error": busy["error"], "retry_after": busy["retry_after"], "band": band}, 429)
        try:
            value = await admission.dispatch(message, band, time.monotonic(), 20)
        finally:
            admission.release(band, key)
        if value["status"] != 200 and not (message.get('worker_channel') and value['status'] == 202):
            return reply({"error": value.get("error", "Controller read unavailable")}, value["status"])
        # Explicit revocation wins even when it arrives during signature verification.
        if daemon.transport.is_revoked(daemon.binding):
            return reply({"error": "Controller placement revoked"}, 503)
        freshness = "current"
        try:
            daemon.require_effect()
        except Fault as error:
            if request.path in ('/v1/sensor', '/v1/provider'):
                return reply({'error': str(error)}, 503)
            freshness = "degraded_snapshot"
        result = {"result": value["result"], "freshness": freshness}
        if "fence" in value:
            result["fence"] = value["fence"]
        if value['status'] == 202:
            result.update(durability=value.get('durability'), request_id=envelope['id'])
        return reply(result, value['status'])

    app.router.add_post("/v1/call", read)
    app.router.add_post("/v1/sensor", read)
    app.router.add_post("/v1/provider", read)
    runner = web.AppRunner(app, access_log=None, handler_cancellation=True)
    await runner.setup()
    try:
        await web.TCPSite(runner, host, port, ssl_context=tls).start()
    except BaseException:
        await runner.cleanup()
        raise
    daemon.app.controller_read_endpoint = advertisement
    return runner
