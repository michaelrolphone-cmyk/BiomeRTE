"""Mac paired Rover owner and outbound-only public ingress."""
import asyncio
import contextlib
import hashlib
import hmac
import json
import logging
import math
import os
import pathlib
import signal
import sys
import tempfile
import time
import urllib.request
from urllib.error import HTTPError
import uuid
from aiohttp import web
from portable_common import read_json
from biomerte.identity import sign
from biomerte.rover import Rover
from biomerte.control_clock import ControlClock
from biomerte.service_routing import ServiceOwnerResolver
from rover_transport import Outbound, VISION_FRESHNESS_SECONDS, derived, local_router
from site_bridge import SiteBridge
from rover_routes import ControllerRoutes

GATEWAY='https://biomerte-controller.cantikash.chatgpt.site'
PUBLIC='https://biomerte-stream-gateway-e0322b2b60c9.herokuapp.com'


class LocalAuthority:
    """Use the running controller API; never run a bundled authority on its database."""
    def __init__(self, directory, caller_home, endpoint='http://127.0.0.1:8740/v1/call'):
        self.endpoint = endpoint
        self.config = read_json(str(pathlib.Path(directory)/'node.json'))
        self.node = self.config['node']
        self.caller_home = pathlib.Path(caller_home)
        self.identity = read_json(str(self.caller_home/'node.json'))

    def call(self, operation, arguments, request_id, auth=None, realm='site', controller=None):
        envelope = dict(site=self.config['site'], realm=realm, operation=operation,
                        arguments=arguments, id=request_id, controller=controller or self.node)
        envelope['auth'] = auth or dict(actor=self.identity['node'],
            signature=sign(str(self.caller_home/'node.key'), envelope))
        request = urllib.request.Request(self.endpoint,
            data=json.dumps(envelope).encode(), headers={'Content-Type':'application/json',
            'User-Agent':'BiomeRTE-Rover-Server/1'})
        with urllib.request.urlopen(request, timeout=20) as response:
            value = json.load(response)
        if 'error' in value:
            raise ConnectionError('Controller rejected Rover request: '+str(value['error']))
        return value['result']


class RoutedRemote(ControllerRoutes):
    def __init__(self, app, home, *, resolver=None, state_home=None, gateway_url=None,
                 vision_provider_state=None, vision_reference_home=None):
        self.gateway_url = gateway_url or GATEWAY
        self.app, self.home = app, home
        self.vision_reference_home = vision_reference_home or home
        self.vision_provider_state = vision_provider_state
        self.identity = read_json(str(home/'node.json'))
        self.vision_route = None
        self.vision_scope = None
        self.service_resolver = resolver if resolver is not None else ServiceOwnerResolver(
            PUBLIC, declarations=lambda: read_json(str(home/'node.json')).get(
                'service_authority_declarations', []))
        super().__init__(app.node, state_home or home, self.signed_request)

    def resolve_new(self, contract, resource):
        if self.vision_scope is not None and (contract, resource) == self.vision_scope[:2]:
            return self.app.node
        owner = self.service_resolver(resource)
        return owner if owner is not None else super().resolve_new(contract, resource)

    def vision_controller_path(self, controller):
        request = urllib.request.Request(PUBLIC + '/api/service-authorities/resolve',
            data=json.dumps({'controller': controller}).encode(),
            headers={'Content-Type': 'application/json',
                     'User-Agent': 'BiomeRTE-Rover-Server/1'})
        with urllib.request.urlopen(request, timeout=5) as response:
            scope = json.load(response)
        authority = scope.get('authority')
        if (scope.get('authority_kind') != 'controller' or scope.get('effect_ready') is not True
                or not isinstance(authority, str) or len(authority) != 64
                or any(value not in '0123456789abcdef' for value in authority)
                or controller not in (authority, *scope.get('controller_aliases', ()))):
            raise ConnectionError('Existing vision lease authority is unavailable')
        path = '/api/controller-runtimes/' + authority + '/call'
        if scope.get('call_path') != path:
            raise ConnectionError('Vision authority returned an invalid controller path')
        return path

    def resume_from_bootstrap(self, owner, path, contract, resource, task):
        try:
            prior = read_json(str(self.vision_reference_home / 'vision-stream-resume.json'))
        except (OSError, ValueError):
            return None
        if (not isinstance(prior, dict)
                or (prior.get('contract'), prior.get('resource'), prior.get('task')) != (contract, resource, task)
                or not all(isinstance(prior.get(key), str) and prior[key] for key in ('session', 'lease'))):
            return None
        try:
            descriptor = self.signed_request(owner, 'stream.attach',
                {'session': prior['session'], 'role': 'server', 'lease': prior['lease']}, managed_path=path)
        except HTTPError as error:
            if error.code == 403:
                return None
            if error.code not in (404, 409, 410):
                raise
            # A stale stream hint can refer to an abandoned reservation after
            # the provider briefly disappeared. Only a bound lease can reopen.
            try:
                current = self.signed_request(owner, 'cap.lease',
                    {'lease': prior['lease']}, managed_path=path)
            except HTTPError as lookup_error:
                if lookup_error.code == 404:
                    return None
                raise
            if current.get('state') != 'bound':
                return None
            try:
                descriptor = self.signed_request(owner, 'stream.open',
                    {'lease': prior['lease']}, managed_path=path)
            except HTTPError as reopen_error:
                if reopen_error.code in (404, 409, 410):
                    return None
                raise
        return dict(descriptor, subscription_lease=prior['lease'])

    def resume_vision(self, contract, resource, task):
        owner = self.app.node
        try:
            path = self.vision_controller_path(owner)
            self.vision_scope = (contract, resource, path)
            descriptor = self.resume_from_bootstrap(owner, path, contract, resource, task)
        except HTTPError as error:
            if error.code == 404:
                return None
            raise
        if descriptor is None:
            try:
                descriptor = self.signed_request(owner, 'stream.resume',
                    {'contract': contract, 'resource': resource, 'task': task}, managed_path=path)
            except HTTPError as error:
                # Some paired callers can acquire their exact resource but
                # lack the optional stream.resume grant. Let the normal
                # owner lifecycle request a separately authorized lease.
                if error.code in (403, 404):
                    return None
                raise
        lease = descriptor['subscription_lease']
        self.leases[lease] = owner
        self.lease_resources[lease] = (contract, resource)
        self.sessions[descriptor['id']] = owner
        self.session_resources[descriptor['id']] = (contract, resource)
        self.vision_route = (lease, descriptor['id'], path)
        return {'id': lease}, descriptor

    @staticmethod
    def write_grant_reference(path, value):
        try:
            if read_json(str(path)) == value:
                return
        except (OSError, ValueError):
            pass
        with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, prefix='.vision-grant-', delete=False) as output:
            temporary = pathlib.Path(output.name)
            try:
                json.dump(value, output)
                output.flush()
                os.fsync(output.fileno())
                os.replace(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)

    def remember_vision_grant(self, descriptor, task):
        if descriptor['contract'] != 'robot.vision.stream:1':
            return
        reference = {'session': descriptor['id'], 'lease': descriptor['subscription_lease'],
                     'contract': descriptor['contract'], 'resource': descriptor['resource'],
                     'task': task, 'generation': descriptor['generation']}
        try:
            self.write_grant_reference(self.vision_reference_home / 'vision-stream-resume.json', reference)
        except OSError:
            logging.warning('Could not record the Rover vision subscription reference')
        # A colocated publisher can recover its grant even while its inbox is busy.
        # An independently placed publisher still discovers grants via its inbox.
        root = self.vision_provider_state or pathlib.Path(os.environ.get('ROVER_VISION_PROVIDER_STATE',
                                          str(self.home.with_name('biome-robot-vision'))))
        try:
            provider = read_json(str(root / 'provider-manifest.json'))
            if (provider.get('provider'), provider.get('resource')) == (descriptor['provider'], descriptor['resource']):
                fields = ('id', 'epoch', 'authority', 'provider', 'lease', 'generation',
                          'resource', 'contract', 'lanes', 'state', 'expires_at')
                self.write_grant_reference(root / 'provider' / 'vision-stream-resume.json',
                                           {key: descriptor[key] for key in fields})
        except (OSError, ValueError):
            logging.warning('Could not record the colocated vision publisher reference')

    def signed_request(self, controller, operation, arguments, *, managed_path=None):
        if managed_path is None and self.vision_scope is not None:
            lease_id, session_id = arguments.get('lease'), arguments.get('session')
            binding = self.session_resources.get(session_id) or self.lease_resources.get(lease_id)
            if operation == 'cap.acquire':
                binding = (arguments.get('contract'), arguments.get('resource'))
            if binding == self.vision_scope[:2]:
                managed_path = self.vision_scope[2]
        if managed_path is None and self.vision_route is not None:
            lease, session, path = self.vision_route
            if arguments.get('lease') == lease or arguments.get('session') == session:
                managed_path = path
        request_id = uuid.uuid4().hex
        envelope = dict(site=self.app.config['site'], realm='site', operation=operation,
                        arguments=arguments, id=request_id, controller=controller)
        auth = dict(actor=self.identity['node'],
                    signature=sign(str(self.home/'node.key'), envelope))
        managed = managed_path is not None or controller in self.controllers
        lifecycle = operation in ('cap.discover', 'cap.acquire', 'cap.lease',
                                  'stream.open', 'stream.attach', 'stream.resume')
        # A busy managed controller must not make a transient reply failure
        # tear down a persistent reservation. Reuse the exact signed ID.
        delays = iter((.5, 1., 2.5, 4.) if managed and lifecycle else ())
        while True:
            try:
                if managed_path is None and controller == self.app.node:
                    return self.app.call(operation, arguments, request_id, auth=auth,
                                         realm='site', controller=controller)
                envelope['auth'] = auth
                endpoint = PUBLIC + managed_path if managed_path else self.gateway_url + '/v1/call'
                request = urllib.request.Request(endpoint,
                    data=json.dumps(envelope).encode(), headers={
                    'Content-Type':'application/json','User-Agent':'BiomeRTE-Rover-Server/1'})
                with urllib.request.urlopen(request, timeout=20) as response:
                    value = json.load(response)
                if 'error' in value:
                    raise ConnectionError('Controller rejected Rover request')
                return value['result']
            except (HTTPError, TimeoutError) as error:
                if isinstance(error, HTTPError) and error.code not in (429, 502, 503, 504):
                    raise
                delay = next(delays, None)
                if delay is None:
                    raise
                time.sleep(delay)


class FreshRover(Rover):
    def report(self, operation, error):
        if not hasattr(self,'_reported'):self._reported={}
        key=(operation,type(error).__name__,str(error)[:200])
        if time.monotonic()-self._reported.get(key,-100)>30:
            self._reported[key]=time.monotonic()
            logging.warning('Rover %s: %s: %s',operation,type(error).__name__,str(error)[:200])

    async def call(self, operation, **args):
        try:return await super().call(operation,**args)
        except Exception as error:
            self.report(operation,error)
            raise

    async def lane(self, descriptor, lane):
        if getattr(self,'local_router',None):
            descriptor={**descriptor,'url':self.local_router+'/'+descriptor['id']}
        try:return await super().lane(descriptor,lane)
        except Exception as error:
            self.report(lane,error)
            raise

    def broadcast(self, lane, message):
        if lane == 'vision':
            from biomerte.stream_router import decode
            metadata, unused = decode(message)
            if metadata.get('type') in ('sensor_manifest', 'world_snapshot'):
                return super().broadcast(lane, message)
            processed = metadata.get('processed_monotonic')
            # Provider and server share this Mac's monotonic clock. This bound
            # is explicitly processing-to-server, not camera capture latency.
            if type(processed) not in (float,int) or not 0 <= time.monotonic()-processed <= VISION_FRESHNESS_SECONDS:
                return
        super().broadcast(lane, message)


class SpiderRover(FreshRover):
    """Correlate browser requests to the same native motion lease used by agents."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.motion_replies = {}
        self.motion_observers = set()
        self.last_motion_update = None

    @property
    def control_ready(self):
        return self._control_ready

    def local_utc(self):
        return self.clock.lower() if self.clock and self.clock.ready else time.time()

    @control_ready.setter
    def control_ready(self, value):
        was_connected = getattr(self, '_control_ready', False)
        self._control_ready = value
        if was_connected and not value:
            self.publish_motion(dict(type='spider.motion', robot_id='spider', spider_motion=None,
                                     command_route_ready=False, motion_sample_fresh=False,
                                     capture_age_upper_s=None, observed_at_ms=int(time.time()*1000)))

    def publish_motion(self, state):
        self.last_motion_update = state
        for queue in self.motion_observers:
            if queue.full():
                queue.get_nowait()
            queue.put_nowait(state)

    @contextlib.asynccontextmanager
    async def motion_updates(self):
        queue = asyncio.Queue(1)
        self.motion_observers.add(queue)
        if self.last_motion_update is not None:
            queue.put_nowait(self.last_motion_update)
        try:
            yield queue
        finally:
            self.motion_observers.discard(queue)

    async def motion_request(self, message):
        user_id = message.get('id')
        if not isinstance(user_id, str) or not 1 <= len(user_id) <= 96:
            raise ValueError('invalid_request_id')
        if message.get('robot_id') != 'spider':
            raise ValueError('wrong_robot')
        kind = message.get('type')
        issued = self.local_utc()
        if kind == 'spider.status':
            expires = issued + 0.9
        elif kind == 'spider.command':
            expiry_ms, issued_ms = message.get('expires_at_ms'), message.get('issued_at_ms')
            if type(expiry_ms) not in (int, float) or not math.isfinite(expiry_ms):
                raise ValueError('expired_intent')
            expires = expiry_ms/1000
            if 'issued_at_ms' in message:
                if type(issued_ms) not in (int,float) or not math.isfinite(issued_ms):
                    raise ValueError('expired_intent')
                issued = issued_ms/1000
            if not issued < expires <= issued + 1:
                raise ValueError('expired_intent')
        else:
            raise ValueError('unknown_spider_request')
        if not self.control_ready:
            raise ValueError('motion_stream_unavailable')
        if self.intent.full():
            previous = self.intent.get_nowait()
            prior = previous['outputs']
            mode, prior_mode = message.get('mode'), prior.get('mode')
            replaces = kind == 'spider.command' and (
                prior.get('type') == 'spider.status' or
                (mode == 'stop' and prior_mode != 'stop') or
                (mode == 'walk' and prior_mode == 'walk'))
            if not replaces:
                self.intent.put_nowait(previous)
                raise ValueError('motion_command_pending')
            old = self.motion_replies.get(prior.get('id'))
            if old is not None and not old.done():
                old.set_result(dict(type='spider.error',robot_id='spider',reason='superseded_intent'))
        wire_id = uuid.uuid4().hex
        request = {key:value for key,value in message.items() if key not in ('issued_at_ms', 'expires_at_ms')}
        request['id'] = wire_id
        self.sequence += 1
        future = self.motion_replies[wire_id] = asyncio.get_running_loop().create_future()
        try:
            self.intent.put_nowait(dict(type='desired', sequence=self.sequence, outputs=request,
                                        issued_at=issued, expires_at=expires))
            response = await asyncio.wait_for(future, 1.25)
            return {**response, 'id':user_id}
        except asyncio.TimeoutError as exc:
            raise ValueError('motion_ack_timeout') from exc
        finally:
            self.motion_replies.pop(wire_id,None)
            # Cancel an unsent intent when its requester goes away.
            if not self.intent.empty():
                pending = self.intent.get_nowait()
                if pending['outputs'].get('id') != wire_id:
                    self.intent.put_nowait(pending)

    def broadcast(self, lane, message):
        if lane != 'control':
            return super().broadcast(lane,message)
        from biomerte.stream_router import decode
        metadata, _ = decode(message)
        if metadata.get('type') == 'actuator_state' and metadata.get('robot_id') == 'spider':
            state = metadata.get('state') or {}
            capture = metadata.get('captured_at_lower')
            now = self.clock.upper() if self.clock and self.clock.ready else time.time()
            age = now - capture if type(capture) in (int,float) else None
            sample = dict(type='spider.motion', robot_id='spider', spider_motion=state.get('motion'),
                          capture_age_upper_s=age,
                          command_route_ready=self.control_ready and state.get('command_route_ready') is True,
                          motion_sample_fresh=(state.get('motion_sample_fresh') is True and
                                               age is not None and 0 <= age < .6),
                          observed_at_ms=int(now * 1000))
            self.publish_motion(sample)
            return
        response = metadata.get('response')
        if metadata.get('type') == 'ack' and isinstance(response,dict) and response.get('robot_id') == 'spider':
            key = response.get('id')
            future = self.motion_replies.get(key) if isinstance(key,str) else None
            if future and not future.done():
                future.set_result(response)

    def stop(self):
        # The actuator's short walk lease expires independently of this host.
        if self.control_ready:
            now = self.local_utc()
            self.sequence += 1
            self.discard_intent()
            self.intent.put_nowait(dict(type='desired',sequence=self.sequence,
                    outputs={'type':'spider.command','robot_id':'spider','id':uuid.uuid4().hex,
                             'mode':'stop','action':'none'},issued_at=now,expires_at=now+.4))

def map_snapshot(rover):
    async def read(map_id, revision):
        if not isinstance(map_id, str) or type(revision) is not int or revision < 0:
            raise web.HTTPBadRequest(text='Expected map ID and revision')
        return await rover.read_capability('robot.map.snapshot:1', {'map_id':map_id, 'revision':revision})
    return read


async def start_drive_owner(rover, directory):
    """Opt in from the particular vision profile sharing this private state directory."""
    path = pathlib.Path(directory) / "config.json"
    if not path.is_file():
        return None
    config = read_json(str(path))
    drive = (config.get("mapping", {}).get("navigation", {}).get("drive") or {})
    if drive.get("contract") != "device.outputs.stream:1":
        return None
    from bounded_drive_owner import DriveOwner
    robot_id = config.get("robot", {}).get("id","rover")
    owner = DriveOwner(rover, directory, robot_id, drive["resource"], drive["masks"])
    await owner.start()
    return owner


async def run():
    home=pathlib.Path.home()/'.local/share/biome-rover-server'
    from logging.handlers import RotatingFileHandler
    logging.basicConfig(level=logging.WARNING,handlers=[RotatingFileHandler(
        home/'runtime.log',maxBytes=1048576,backupCount=1)])
    app=LocalAuthority(pathlib.Path.home()/'.local/share/biomerte-controller',home)
    secret=app.config['stream_router_secret']
    remote=RoutedRemote(app,home)
    clock=ControlClock()
    clock_start=asyncio.create_task(clock.start())
    rover=FreshRover(remote,{'robot.vision.stream:1':'robotvision.mac.ae3c74c06d1909a1ccdc',
                           'device.outputs.stream:1':'stepper.c3.146393940f28'},task='rover-site-server',clock=clock)
    rover.local_router=local_router(os.environ.get('BIOMERTE_LOCAL_STREAM_ROUTER'))
    if rover.local_router:
        if not hasattr(rover,'require_provider_ready'):
            raise RuntimeError('Native runtime requires versioned provider-peer readiness support')
        rover.require_provider_ready=True
    spider = None
    spider_resource = os.environ.get('ROVER_SPIDER_VISION_RESOURCE')
    spider_state = home.with_name('biome-spider-vision')
    if spider_resource or (spider_resource is None and (spider_state / 'provider-manifest.json').is_file()):
        manifest = read_json(str(spider_state / 'provider-manifest.json'))
        if spider_resource is None:
            # An installed local provider already has a stable resource identity.
            spider_resource = rover.resources['robot.vision.stream:1'] + '.spider'
        if (manifest.get('robot_id'), manifest.get('resource')) != ('spider', spider_resource):
            raise ValueError('Spider vision resource does not match the local provider')
        from local_robot_stream import LocalRobotStreams
        spider = LocalRobotStreams(spider_state, manifest['robot_id'], spider_resource, clock)
    bridge=SiteBridge(rover,derived(secret,'rover-site'),
        {'forward':1,'reverse':2,'left':3,'right':4},snapshot=map_snapshot(rover),
        intent_ttl_ms=int(os.environ.get('ROVER_INTENT_TTL_MS','500')),spider=spider)
    application=bridge.app()
    async def inspect_stream(request):
        if not hmac.compare_digest(request.headers.get('X-Router-Inspect',''),derived(secret,'router-inspect')):
            raise web.HTTPUnauthorized()
        value=await request.json()
        if (not isinstance(value,dict) or set(value)!={'authority','session'} or
            value['authority']!=app.node or not isinstance(value['session'],str) or
            len(value['session'])!=32 or any(c not in '0123456789abcdef' for c in value['session'])):
            raise web.HTTPBadRequest()
        try:
            grant=await asyncio.to_thread(app.call,'stream.inspect',{'session':value['session']},uuid.uuid4().hex,realm='site')
            return web.json_response(grant)
        except Exception:
            raise web.HTTPConflict(text='Stream authority unavailable')
    application.router.add_post('/internal/stream/inspect',inspect_stream)
    runner=web.AppRunner(application)
    await runner.setup()
    transport=None
    stopped=asyncio.Event()
    loop=asyncio.get_running_loop()
    for sig in (signal.SIGTERM,signal.SIGINT):
        loop.add_signal_handler(sig,stopped.set)
    waiter=None
    drive = None
    try:
        drive = await start_drive_owner(rover, os.environ.get("ROVER_NAVIGATION_STATE",
                                           str(home.with_name("biome-robot-vision"))))
        await web.TCPSite(runner,'127.0.0.1',8093).start()
        transport=asyncio.create_task(Outbound(PUBLIC,'http://127.0.0.1:8093',secret,rover.local_router,
                                               shared_site_vision=True).run())
        waiter=asyncio.create_task(stopped.wait())
        done,unused=await asyncio.wait((transport,waiter),return_when=asyncio.FIRST_COMPLETED)
        if transport in done:await transport
    finally:
        if transport:
            transport.cancel()
            with contextlib.suppress(asyncio.CancelledError):await transport
        if waiter:
            waiter.cancel()
            with contextlib.suppress(asyncio.CancelledError):await waiter
        if drive:
            await drive.close()
        await runner.cleanup()
        clock_start.cancel()
        await asyncio.gather(clock_start,return_exceptions=True)
        await clock.close()

if __name__=='__main__':
    try:asyncio.run(run())
    except KeyboardInterrupt:pass
