"""Send published stream lifecycle changes independently of application traffic."""
import asyncio
import logging
import re
from urllib.parse import urlsplit

from . import shared_streams, streams
from .api import Context
from .store import Fault

LOG = logging.getLogger(__name__)
ADMISSION_RECORDS = frozenset(("_stream_grants", "leases", "guards", "peers",
                               "_redeploy_resources", "_redeployments"))


def snapshot_streams(tx, app, *, resources=None):
    """Use the same SQLite transaction as the checkpoint, including its fences."""
    ctx = Context(app)
    result = {}
    for grant in tx.matching("_stream_grants", ("open",)):
        if resources is not None and grant.get("resource") not in resources:
            continue
        try:
            streams.valid(tx, ctx, grant)
            consumers = sorted(member["id"] for member in shared_streams.consumers(tx, grant))
        except Fault as exc:
            if exc.status not in (403, 404, 409):
                raise
            continue
        result[(grant["authority"], grant["id"])] = {
            "type": "state", "session": grant["id"], "epoch": grant["epoch"],
            "generation": grant["generation"], "expires_at": grant["expires_at"],
            "consumers": consumers}
    return result


def advertised_grant(grant, publishers):
    from .stream_lifecycle import PROTOCOL
    publisher = publishers.get(grant["authority"])
    return dict(grant, lifecycle_push=PROTOCOL) if publisher is not None and publisher.attached else grant


class StreamPublisher:
    def __init__(self, daemon, authority, secret, origin):
        self.daemon = daemon
        self.authority, self.secret, self.origin = authority, secret, origin.rstrip("/")
        self.states = None
        self.changed = asyncio.Event()
        self.attached = False

    def published(self, states):
        if states is not self.states and states != self.states:
            self.states = states
            self.changed.set()

    async def send_changes(self, ws, watched):
        sent = {}
        while True:
            await self.changed.wait()
            self.changed.clear()
            if self.states is None:
                continue
            for session in set(sent) - watched:
                del sent[session]
            current = {sid: self.states.get((self.authority, sid), {"type": "closed", "session": sid})
                       for sid in watched}
            changes = [state for sid, state in current.items() if state != sent.get(sid)]
            if not changes:
                continue
            await self.daemon.transport.validate(self.daemon.binding, preparing=False)
            for state in changes:
                await ws.send_json(state)
            sent = current

    async def run_once(self):
        from .stream_lifecycle import challenge_proof, lifecycle_path, publisher_header
        from aiohttp import WSMsgType
        await self.daemon.transport.validate(self.daemon.binding, preparing=False)
        url = self.origin + lifecycle_path(self.authority)
        headers = {"Authorization": publisher_header(self.authority, self.secret)}
        async with self.daemon.session.ws_connect(url, headers=headers, heartbeat=15) as ws:
            challenge = await ws.receive_json(timeout=5)
            if not isinstance(challenge, dict) or challenge.get("type") != "challenge":
                raise ValueError("Router lifecycle challenge required")
            await ws.send_json({"type": "proof", "proof": challenge_proof(
                self.secret, self.authority, challenge["nonce"])})
            watched = set()

            async def subscriptions():
                async for msg in ws:
                    if msg.type != WSMsgType.TEXT:
                        return
                    request = msg.json()
                    sessions = request.get("sessions")
                    if (request.get("type") != "watch" or not isinstance(sessions, list)
                            or any(not isinstance(sid, str) or not re.fullmatch("[0-9a-f]{32}", sid)
                                   for sid in sessions)):
                        raise ValueError("Invalid lifecycle subscription")
                    self.attached = True
                    watched.clear()
                    watched.update(sessions)
                    self.changed.set()

            tasks = [asyncio.create_task(subscriptions()), asyncio.create_task(self.send_changes(ws, watched))]
            try:
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()
            finally:
                self.attached = False
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)

    async def run(self):
        delay = 1
        while True:
            try:
                await self.run_once()
                delay = 1
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                LOG.debug("Stream lifecycle link unavailable: %s", type(exc).__name__)
            await asyncio.sleep(delay)
            delay = min(15, delay * 2)


def stream_publishers(daemon):
    result = {}
    ctx = Context(daemon.app)
    for node in {daemon.app.node, *daemon.app.controller_aliases}:
        try:
            secret, url = streams.settings(ctx, node)
        except Fault:
            continue
        parsed = urlsplit(url)
        if (parsed.scheme == "wss" and parsed.hostname and not parsed.username and not parsed.password
                and not parsed.query and not parsed.fragment):
            result[node] = StreamPublisher(daemon, node, secret, url)
    return result
