"""LAN sensor waiters and demand-only relay using the existing worker poll."""
import asyncio
import base64
from pathlib import Path
import logging
import threading

from aiohttp import ClientSession, ClientTimeout, Fingerprint
from biomerte.checkpoint_peer import endpoint
from biomerte.identity import sign
from biomerte.sensor_provider import respond
from biomerte.store import encode, uid

from fresh_observation import CONTRACTS, capture


def location(value):
    if not isinstance(value, dict):
        return None
    try:
        url=value['url']
        pin=bytes.fromhex(value['cert_sha256'])
        if len(pin)!=32 or not url.endswith('/v1/sensor'):
            return None
        return (endpoint(url[:-len('/v1/sensor')])+'/v1/sensor', pin)
    except (KeyError, TypeError, ValueError):
        return None


class ProviderSamples:
    def __init__(self, remote, client, resource, contracts=CONTRACTS):
        self.remote, self.client, self.resource = remote, client, resource
        self.condition = threading.Condition()
        self.endpoint = None
        self.stopped = False
        self.pending, self.seen, self.tasks = {}, {}, {}
        self.contracts = frozenset(contracts) & CONTRACTS
        for contract in self.contracts:
            for local in (False, True):
                threading.Thread(target=self.run,args=(contract,local),daemon=True,
                                 name=('sensor-lan-' if local else 'sensor-relay-')+contract).start()

    def update(self, poll):
        with self.condition:
            self.endpoint = location(poll.get('fresh_sensor_lan'))
            for item in poll.get('fresh_sample_work', []):
                name = item.get('contract')
                if (name in self.contracts and item.get('resource') == self.resource and
                        isinstance(item.get('hint'),str) and len(item['hint']) == 32 and self.seen.get(name) != item['hint']):
                    self.seen[name] = self.pending[name] = item['hint']
            self.condition.notify_all()

    def stop(self):
        with self.condition:
            self.stopped = True
            for loop, task in self.tasks.values():
                if not loop.is_closed():
                    loop.call_soon_threadsafe(task.cancel)
            self.condition.notify_all()

    def run(self, contract, local):
        async def serve():
            with self.condition:
                self.tasks[(contract,local)] = (asyncio.get_running_loop(),asyncio.current_task())
            async with ClientSession(timeout=ClientTimeout(total=10, sock_connect=1)) as session:
                previous_route = pin = None
                previous_key = signer = None
                while True:
                    with self.condition:
                        self.condition.wait_for(lambda:self.stopped or
                            (self.endpoint is not None if local else contract in self.pending))
                        if self.stopped:
                            return
                        route = self.endpoint
                        if not local:
                            self.pending.pop(contract)
                    async def call(operation, args):
                        nonlocal previous_route, pin, previous_key, signer
                        # Both routes use the same independently enrolled local machine key.
                        # These short-lived nonce requests must never trigger enrollment.
                        identity = self.remote.gateway.machine_identity(self.remote.node)
                        if not identity:
                            raise ValueError('No local enrolled machine key')
                        site,actor,key = identity
                        body = dict(site=site, realm='site', id=uid(), operation=operation, arguments=args)
                        key_stat = Path(key).stat()
                        key_id = (site,actor,key,key_stat.st_dev,key_stat.st_ino,key_stat.st_mtime_ns,key_stat.st_size)
                        if key_id != previous_key:
                            try:
                                from cryptography.hazmat.primitives import hashes, serialization
                                from cryptography.hazmat.primitives.asymmetric import padding
                                private = serialization.load_pem_private_key(Path(key).read_bytes(), password=None)
                                def signer(payload):
                                    return base64.b64encode(private.sign(encode(payload).encode(),
                                        padding.PKCS1v15(), hashes.SHA256())).decode('ascii')
                            except ImportError:
                                def signer(payload):
                                    return sign(key,payload)
                            previous_key = key_id
                        envelope = dict(body, auth=dict(actor=actor, signature=signer(body)))
                        if not local:
                            # Use the existing gateway HTTP transport, once. Normal durable
                            # action retries could otherwise outlive this challenge.
                            gateway = self.remote.gateway
                            reply = await asyncio.to_thread(gateway.request, gateway.ORIGIN + '/v1/call', envelope)
                            return reply['result']
                        # The SSL object participates in aiohttp's connection-pool key.
                        if route != previous_route:
                            pin, previous_route = Fingerprint(route[1]), route
                        async with session.post(route[0],json=envelope,ssl=pin,
                                                allow_redirects=False) as response:
                            if response.status != 200:
                                raise ValueError('Sensor channel returned HTTP '+str(response.status))
                            return (await response.json())['result']
                    async def observe(name):
                        return await asyncio.to_thread(capture, self.client, name)
                    try:
                        await respond(call, observe, self.remote.node, self.resource, contract)
                    except Exception as error:
                        logging.getLogger(__name__).debug('Sensor %s paused: %s',contract,type(error).__name__)
                        if local:
                            with self.condition:
                                self.condition.wait_for(lambda:self.stopped or self.endpoint!=route,timeout=15)
        try:
            asyncio.run(serve())
        except asyncio.CancelledError:
            pass
        finally:
            with self.condition:
                self.tasks.pop((contract,local),None)
