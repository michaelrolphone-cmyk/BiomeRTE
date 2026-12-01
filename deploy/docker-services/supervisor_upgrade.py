"""Recreate one supervisor from its installed Docker configuration."""
import copy
import http.client
import io
import json
import os
import re
import subprocess
import uuid
from urllib.parse import quote, urlsplit, unquote

from biomerte.docker_services import DockerEngine, DockerError

API = '/v1.24/'
OWNER = 'org.biomerte.service.supervisor'
OVERRIDES = OWNER + '.override-keys'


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
    # Inspect/create on the same Engine API revision so modern structured mounts
    # and network settings are present even when the daemon also supports 1.24.
    version = engine.version().get('ApiVersion', '')
    if re.fullmatch(r'[0-9]+\.[0-9]+', version):
        engine.api_prefix = '/v'+version+'/'
    return engine


def environment_delta(installed, inherited, pinned):
    def entries(values):
        return {item.split('=', 1)[0]: item for item in values or []}
    current, base = entries(installed), entries(inherited)
    # A key without '=' asks the Engine to remove an inherited variable.
    return ([entry for key, entry in current.items() if key in pinned or base.get(key) != entry] +
            sorted((set(base) | set(pinned)) - set(current)))


def endpoint_config(endpoint, old_id):
    config = {key: copy.deepcopy(endpoint[key]) for key in ('IPAMConfig', 'Links', 'DriverOpts', 'GwPriority')
              if endpoint.get(key)}
    aliases = [name for name in endpoint.get('Aliases') or [] if name not in (old_id, old_id[:12])]
    if aliases:
        config['Aliases'] = aliases
    return config


def plan(previous, old_image, image_id):
    installed, inherited = previous['Config'], old_image['Config']
    labels = installed.get('Labels') or {}
    image_labels = inherited.get('Labels') or {}
    pinned = json.loads(labels.get(OVERRIDES, '{}'))
    environment = environment_delta(installed.get('Env'), inherited.get('Env'), pinned.get('env', []))
    overrides = {k:v for k,v in labels.items() if k not in (OWNER,OVERRIDES) and
                 (k in pinned.get('labels', []) or image_labels.get(k) != v)}
    # The Engine exposes a merged Config. Keep only override *names* as provenance
    # so a future image default matching an operator's value cannot erase that pin.
    provenance = {'env':sorted(entry.split('=',1)[0] for entry in environment), 'labels':sorted(overrides)}
    overrides[OWNER] = labels[OWNER]
    overrides[OVERRIDES] = json.dumps(provenance,separators=(',',':'))
    desired = {'Image':image_id, 'Env':environment, 'Labels':overrides}
    for key in ('Entrypoint', 'Cmd', 'User', 'WorkingDir', 'Healthcheck', 'StopSignal', 'StopTimeout',
                'Domainname', 'Tty', 'OpenStdin', 'StdinOnce', 'NetworkDisabled', 'MacAddress'):
        if key in installed and installed[key] != inherited.get(key) and installed[key] is not None:
            desired[key] = installed[key]
    if installed.get('Hostname') and installed['Hostname'] != previous['Id'][:12]:
        desired['Hostname'] = installed['Hostname']
    return installed_layout(previous, desired, inherited)


def installed_layout(previous, desired, inherited):
    """Keep operator mounts, published ports and network endpoints across recreation."""
    installed = previous['Config']
    host = copy.deepcopy(previous['HostConfig'])
    desired['HostConfig'] = host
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


def recover(engine, record, update):
    """Resolve a process death using only the original and staged immutable IDs."""
    name, old_id = record['name'], record['old']
    original = engine.inspect(old_id)
    candidate = engine.inspect(record.get('candidate', record['staging']))
    current = engine.inspect(name)
    ids = {item['Id'] for item in (original, candidate) if item}
    if current and current['Id'] not in ids:
        raise RuntimeError('Another container took the supervisor name during recovery')
    for item in (original, candidate):
        if item and (item['Config'].get('Labels') or {}).get(OWNER) != record['worker']:
            raise RuntimeError('Supervisor recovery container no longer has its ownership label')
    if candidate and current and current['Id'] == candidate['Id'] and current['State'].get('Running') and not current['State'].get('Restarting'):
        if original:
            engine.request('DELETE', API+'containers/'+quote(old_id, safe=''))
        return
    if not original:
        raise RuntimeError('Original supervisor is missing and replacement is not running')
    if candidate:
        engine.request('DELETE', API+'containers/'+quote(candidate['Id'], safe='')+'?force=1')
    update.restore()
    path = API+'containers/'+quote(old_id, safe='')
    if original['Name'].lstrip('/') != name:
        engine.request('POST', path+'/rename?name='+quote(name, safe=''))
    if record['running'] and not original['State'].get('Running'):
        engine.request('POST', path+'/start')


def replace(engine, name, previous, image_id, update, journal=None):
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
    if journal:
        journal.arm(name, current['Config']['Labels'][OWNER], old, original_running, staging, update)
    try:
        candidate = engine.request('POST', API+'containers/create?name='+quote(staging, safe=''), desired)['Id']
        if journal:
            journal.created(candidate)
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
            if not candidate and journal:
                staged = engine.inspect(staging)
                candidate = staged['Id'] if staged else None
            if candidate:
                engine.request('DELETE', container(candidate, '?force=1'))
            if cutover:
                update.restore()
                original = engine.inspect(old)
                if original['Name'].lstrip('/') != name:
                    rename(old, name)
                if original_running and not original['State'].get('Running'):
                    engine.request('POST', container(old, '/start'))
            if journal:
                journal.clear()
        except Exception:
            raise RuntimeError('Supervisor upgrade and automatic rollback failed; original ID ' + old) from None
        raise RuntimeError('Supervisor upgrade failed while ' + stage + '; original retained') from None
    engine.request('DELETE', container(old))
    if journal:
        journal.clear()
