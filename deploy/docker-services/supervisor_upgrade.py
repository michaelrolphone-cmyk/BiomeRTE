"""Recreate one supervisor from its installed Docker configuration."""
import copy
import http.client
import io
import json
import os
import subprocess
import uuid
from urllib.parse import quote, urlsplit, unquote

from biomerte.docker_services import DockerEngine, DockerError

API = '/v1.24/'
OWNER = 'org.biomerte.service.supervisor'


def inspect_named(docker, name):
    process = subprocess.Popen([docker, 'inspect', '--type', 'container', name],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    body, error = process.communicate()
    if not process.returncode:
        return json.loads(body.decode())[0]
    if b'no such' in error.lower():
        return None
    raise RuntimeError('Unable to inspect the named Docker supervisor')


class ContextEngine(DockerEngine):
    """Forward structured Engine requests through the selected remote CLI context."""
    def __init__(self, docker):
        super().__init__()
        self.docker = docker

    def request(self, method, path, value=None, **kwargs):
        if path.startswith(API):
            path = self.api_prefix + path[len(API):]
        body = json.dumps(value).encode() if value is not None else b''
        wire = ('%s %s HTTP/1.1\r\nHost: docker\r\nConnection: close\r\n'
                'Content-Type: application/json\r\nContent-Length: %d\r\n\r\n' %
                (method, path, len(body))).encode('ascii') + body
        process = subprocess.Popen([self.docker, 'system', 'dial-stdio'], stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            response, _ = process.communicate(wire, timeout=45)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
            raise RuntimeError('Docker context request timed out') from None
        if process.returncode:
            raise RuntimeError('Cannot reach the supervisor through the selected Docker context')
        class ResponseSocket:
            def makefile(self, mode):
                return io.BytesIO(response)
        reply = http.client.HTTPResponse(ResponseSocket())
        reply.begin()
        raw = reply.read()
        if reply.status >= 300:
            error = DockerError('Docker request returned HTTP %s' % reply.status)
            error.status = reply.status
            raise error
        return json.loads(raw.decode()) if raw else {}


def selected_engine(docker):
    host = os.environ.get('DOCKER_HOST')
    if os.environ.get('DOCKER_CONTEXT') or not host:
        probe = subprocess.Popen([docker, 'context', 'inspect', '--format', '{{.Endpoints.docker.Host}}'],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        output, _ = probe.communicate()
        if not probe.returncode:
            host = output.decode().strip()
        elif os.environ.get('DOCKER_CONTEXT'):
            raise RuntimeError('Cannot resolve the selected Docker context')
    host = host or 'unix:///var/run/docker.sock'  # Docker 17.06 predates contexts.
    endpoint = urlsplit(host)
    engine = DockerEngine(unquote(endpoint.path), timeout=45) if endpoint.scheme == 'unix' else ContextEngine(docker)
    engine.version()
    return engine


def environment_delta(installed, inherited):
    def entries(values):
        return {item.split('=', 1)[0]: item for item in values or []}
    current, base = entries(installed), entries(inherited)
    # A key without '=' asks the Engine to remove an inherited variable.
    return ([entry for key, entry in current.items() if base.get(key) != entry] +
            [key for key in base if key not in current])


def endpoint_config(endpoint, old_id):
    config = {key: copy.deepcopy(endpoint[key]) for key in ('IPAMConfig', 'Links', 'DriverOpts', 'GwPriority')
              if endpoint.get(key)}
    aliases = [name for name in endpoint.get('Aliases') or [] if name not in (old_id, old_id[:12])]
    if aliases:
        config['Aliases'] = aliases
    return config


def plan(previous, old_image, image_id):
    installed, inherited = previous['Config'], old_image['Config']
    host = copy.deepcopy(previous['HostConfig'])
    desired = {'Image':image_id, 'HostConfig':host,
               'Env':environment_delta(installed.get('Env'), inherited.get('Env')),
               'Labels':{k:v for k,v in (installed.get('Labels') or {}).items()
                         if k == OWNER or (inherited.get('Labels') or {}).get(k) != v}}
    for key in ('Entrypoint', 'Cmd', 'User', 'WorkingDir', 'Healthcheck', 'StopSignal', 'StopTimeout',
                'Domainname', 'Tty', 'OpenStdin', 'StdinOnce', 'NetworkDisabled', 'MacAddress'):
        if key in installed and installed[key] != inherited.get(key) and installed[key] is not None:
            desired[key] = installed[key]
    if installed.get('Hostname') and installed['Hostname'] != previous['Id'][:12]:
        desired['Hostname'] = installed['Hostname']
    # Anonymous volumes have daemon-generated names. Reattach the same volume.
    # Explicit binds, tmpfs, and structured --mount options are already in HostConfig.
    binds = host.get('Binds') or []
    bound = {parts[1] for item in binds for parts in [item.split(':')] if len(parts) >= 2}
    structured = {m.get('Target'):m for m in host.get('Mounts') or []}
    for mount in previous.get('Mounts', []):
        if mount.get('Type') != 'volume' or mount['Destination'] in bound:
            continue
        target = mount['Destination']
        if target in structured:
            structured[target]['Source'] = mount['Name']
        else:
            binds.append('%s:%s:%s' % (mount['Name'], target, mount.get('Mode') or ('rw' if mount.get('RW') else 'ro')))
    if binds:
        host['Binds'] = binds
    ports = host.get('PortBindings') or {}
    for key, assigned in (previous['NetworkSettings'].get('Ports') or {}).items():
        if assigned and (key not in ports or any(b.get('HostPort') in ('', '0', None) for b in ports[key] or [])):
            ports[key] = assigned
    if ports:
        host['PortBindings'] = ports
    desired['ExposedPorts'] = {key:{} for key in (installed.get('ExposedPorts') or {})
                               if key not in (inherited.get('ExposedPorts') or {}) or key in ports}
    desired['ExposedPorts'].update({key:{} for key in ports})
    mode = host.get('NetworkMode') or 'default'
    extra = []
    for name, endpoint in (previous['NetworkSettings'].get('Networks') or {}).items():
        config = endpoint_config(endpoint, previous['Id'])
        primary = name == mode or mode == 'default' and name == 'bridge' or mode == endpoint.get('NetworkID')
        if primary:
            if name not in ('bridge','host','none'):
                desired['NetworkingConfig'] = {'EndpointsConfig':{name:config}}
        else:
            extra.append((name, config))
    return desired, extra


def replace(engine, name, previous, image_id, update):
    old = previous['Id']
    suffix = uuid.uuid4().hex[:12]
    staging, backup = name + '-upgrade-' + suffix, name + '-previous-' + suffix
    def container(identifier, action=''):
        return API + 'containers/' + quote(identifier, safe='') + action
    def rename(identifier, target):
        engine.request('POST', container(identifier, '/rename?name=' + quote(target, safe='')))
    current = engine.inspect(name)
    if not current or current['Id'] != old:
        raise RuntimeError('Supervisor identity changed before upgrade')
    image = engine.image(current['Image'])
    if not image:
        raise RuntimeError('Cannot read the immutable original supervisor image configuration')
    desired, extra = plan(current, image, image_id)
    candidate = None
    original_running = bool(current.get('State', {}).get('Running'))
    stage = 'creating the replacement'
    cutover = False
    try:
        candidate = engine.request('POST', API+'containers/create?name='+quote(staging, safe=''), desired)['Id']
        stage = 'replacing the supervisor'
        cutover = True
        if original_running:
            engine.request('POST', container(old, '/stop?t=10'))
        update.apply()
        rename(old, backup)
        rename(candidate, name)
        for network, endpoint in extra:
            engine.request('POST', API+'networks/'+quote(network, safe='')+'/connect',
                           {'Container':candidate, 'EndpointConfig':endpoint})
        stage = 'starting the replacement'
        engine.request('POST', container(candidate, '/start'))
        state = engine.inspect(candidate)['State']
        if not state.get('Running') or state.get('Restarting'):
            raise RuntimeError('Replacement did not stay running')
    except BaseException:
        # Docker errors may contain private environment or diagnostic arguments.
        # Address only verified immutable IDs and keep the original volumes.
        try:
            if candidate:
                engine.request('DELETE', container(candidate, '?force=1'))
            if cutover:
                update.restore()
                original = engine.inspect(old)
                if original['Name'].lstrip('/') != name:
                    rename(old, name)
                if original_running and not original['State'].get('Running'):
                    engine.request('POST', container(old, '/start'))
        except Exception:
            raise RuntimeError('Supervisor upgrade and automatic rollback failed; original ID ' + old) from None
        raise RuntimeError('Supervisor upgrade failed while ' + stage + '; original retained') from None
    engine.request('DELETE', container(old))
