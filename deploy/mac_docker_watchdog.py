#!/usr/bin/env python3
"""Independent macOS watchdog for the Docker Desktop engine and BiomeRTE supervisor."""
import argparse
import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import subprocess
import sys
import tempfile
import time

HOME = Path.home()
STATE = HOME / '.local/share/biomerte-docker-watchdog'
PROVIDER = HOME / '.local/share/biome-mac-docker/manifest.json'
RECOVERY = HOME / '.local/share/biomerte-controller/recovery'
SOCKET = HOME / '.docker/run/docker.sock'
DOCKER = '/usr/local/bin/docker'
CONTEXT = 'desktop-linux'
NAME = 'biomerte-service-runner'
OWNER = 'org.biomerte.service.supervisor'
LABEL = 'org.biomerte.docker-watchdog'
INTERVAL = 30
GRACE = 120
MAX_GAP = 100
COOLDOWN = 600


def save(path, raw):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


def write_json(path, value):
    save(path, (json.dumps(value, sort_keys=True) + '\n').encode())


def read(path, default=None):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return default


def docker(*args, timeout=8):
    result = subprocess.run([DOCKER, *args], capture_output=True,
                            timeout=timeout, check=True)
    return result.stdout.decode().strip()


def desktop():
    """Require explicit local enrollment and Docker Desktop's own active context."""
    if sys.platform != 'darwin' or os.getuid() == 0:
        return {'state': 'not_mac_user'}
    if any(os.environ.get(k) for k in ('DOCKER_HOST', 'DOCKER_CONTEXT', 'DOCKER_CONFIG',
                                       'DOCKER_TLS_VERIFY', 'DOCKER_CERT_PATH')):
        return {'state': 'docker_override'}
    if (STATE / 'paused').exists() or (RECOVERY / 'paused').exists():
        return {'state': 'paused'}
    if (read(STATE / 'config.json', {}).get('enabled') is not True or
            read(RECOVERY / 'config.json', {}).get('enabled', True) is not True):
        return {'state': 'disabled'}
    provider = read(PROVIDER, {})
    if (provider.get('desktop') is not True or provider.get('enabled', True) is not True or
            provider.get('socket') != str(SOCKET) or provider.get('executable') != DOCKER):
        return {'state': 'external_engine'}
    if docker('context', 'show') != CONTEXT:
        return {'state': 'other_context'}
    info = json.loads(docker('context', 'inspect', CONTEXT))[0]
    if info['Name'] != CONTEXT or info['Endpoints']['docker']['Host'] != 'unix://' + str(SOCKET):
        return {'state': 'other_socket'}
    try:
        status = json.loads(docker('desktop', 'status', '--format', 'json'))
    except subprocess.CalledProcessError as exc:
        # Desktop sometimes exits during its own detached restart. A stopped
        # state alone is never an instruction to start it.
        if b'Could not retrieve status. Is Docker Desktop running?' in (exc.stderr or b'') + (exc.stdout or b''):
            return {'state': 'desktop_stopped'}
        raise
    if status.get('PauseType') or status.get('Paused'):
        return {'state': 'paused'}
    return {'state': 'desktop_' + status['Status'].lower(), 'session': status.get('SessionID')}


def probe(path):
    # A total request deadline also covers peers that drip-feed the response.
    result = subprocess.run(['/usr/bin/curl', '--disable', '--silent', '--noproxy', '*',
                             '--unix-socket', str(SOCKET), '--max-time', '5', '--max-filesize', '65536',
                             '--write-out', '\n%{http_code}', 'http://localhost/' + path],
                            capture_output=True, timeout=8)
    if result.returncode:
        return {7: 'refused', 28: 'timeout', 52: 'empty', 56: 'reset'}.get(result.returncode, 'unknown')
    body, _, status = result.stdout.rpartition(b'\n')
    if b'paused' in body.lower() or b'resource saver' in body.lower():
        return 'paused'
    if status != b'200':
        return status.decode() if status.isdigit() else 'unknown'
    if path == '_ping':
        return 'ok' if body.strip() == b'OK' else 'invalid'
    try:
        return 'ok' if json.loads(body).get('Version') else 'invalid'
    except (ValueError, AttributeError):
        return 'invalid'


def crashed(cid, state):
    """A manual stop can also return a nonzero code. Require an observed crash."""
    if (state.get('Status') != 'exited' or state.get('Running') or state.get('Paused') or
            state.get('Restarting') or not state.get('ExitCode')):
        return False
    finished = datetime.datetime.fromisoformat(state['FinishedAt'][:19] + '+00:00').timestamp()
    if time.time() - finished < INTERVAL:
        return False
    events = docker('--context', CONTEXT, 'events', '--filter', 'type=container',
                    '--filter', 'container=' + cid, '--since', str(int(finished) - 2),
                    '--until', str(int(time.time())), '--format', '{{.Action}}').splitlines()
    return ('die' in events and not set(events).intersection({'stop', 'kill', 'start', 'destroy', 'restart'})
            and (state.get('OOMKilled') or state['ExitCode'] not in (137, 143)))


def local_controller(worker):
    """Observe the managed child's own readiness. Never start or stop a child."""
    candidates = docker('--context', CONTEXT, 'container', 'ls', '--no-trunc',
                        '--filter', 'label=org.biomerte.service.managed=true',
                        '--filter', 'label=org.biomerte.service.worker=' + worker,
                        '--filter', 'label=org.biomerte.service.id=site-controller-runtime',
                        '--format', '{{.ID}}').splitlines()
    if not candidates:
        # A peer may own the controller. Absence cannot authorize a restart.
        return 'not_local'
    if len(candidates) != 1 or not re.fullmatch('[a-f0-9]{64}', candidates[0]):
        return 'ambiguous'
    # Return no grant labels, environment, command output or probe bodies.
    template = ('{{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}'
                '{{range .State.Health.Log}} {{.End}}{{end}}{{end}}')
    fields = docker('--context', CONTEXT, 'container', 'inspect', '--format',
                    template, candidates[0]).split()
    if fields[:2] in (['running', 'starting'], ['running', 'unhealthy']):
        return fields[1]
    if fields[:2] != ['running', 'healthy'] or len(fields) < 3:
        return 'unverified'
    try:
        end = datetime.datetime.fromisoformat(fields[-1].replace('Z', '+00:00'))
        if end.tzinfo is None or not 0 <= time.time() - end.timestamp() <= MAX_GAP:
            return 'stale'
    except (ValueError, OverflowError):
        return 'unverified'
    return 'ready'


def inspect_runner():
    # Do not export the container environment, mounts or health log.
    template = ('[{{json .Id}},{{json .Name}},{{json .Config.Labels}},'
                '{{json .HostConfig.RestartPolicy.Name}},{{json .State}}]')
    try:
        raw = docker('--context', CONTEXT, 'container', 'inspect', '--format', template, NAME)
    except subprocess.CalledProcessError:
        return {'state': 'runner_unavailable'}
    cid, name, labels, policy, state = json.loads(raw)
    owner = read(STATE / 'config.json', {}).get('worker_id')
    if (not owner or not re.fullmatch('[0-9a-f]{64}', cid) or name != '/' + NAME or
            not labels or labels.get(OWNER) != owner or policy not in ('unless-stopped', 'always')):
        return {'state': 'runner_not_enrolled'}
    if state['Status'] == 'running' and state.get('Running') and not state.get('Paused'):
        try:
            controller = local_controller(owner)
        except (OSError, subprocess.SubprocessError):
            controller = 'unverified'
        return {'state': 'healthy' if controller == 'ready' else 'runner_running',
                'local_controller': controller}
    if crashed(cid, state):
        return {'state': 'runner_crashed', 'container': cid, 'finished': state['FinishedAt']}
    return {'state': 'runner_' + state['Status']}


def observe():
    current = desktop()
    if current['state'] not in ('desktop_running', 'desktop_stopped') or (
            current['state'] == 'desktop_running' and not current.get('session')):
        return current
    ping, version = probe('_ping'), probe('version')
    current.update(ping=ping, version=version)
    faults = ('500', '502', '503', '504', 'refused', 'timeout', 'empty', 'reset')
    if ping in faults and version in faults:
        if current['state'] == 'desktop_running':
            current['state'] = 'engine_down'
        elif ping == version == 'refused':
            current['state'] = 'engine_stopped'
    elif ping == version == 'ok' and current['state'] == 'desktop_running':
        current.update(inspect_runner())
    else:
        current['state'] = 'inconclusive'
    return current


def target(check):
    if check['state'] == 'engine_down':
        return 'desktop:' + check['session']
    if check['state'] == 'runner_crashed':
        return check['container'] + ':' + check['finished']
    return None


def issue(state, now, service, *args):
    # Record the attempt before touching Docker. Never infer success from exit 0.
    action = state['last_action'] = {'at': now, 'service': service, 'outcome': 'requested'}
    write_json(STATE / 'status.json', state)
    try:
        docker(*args, timeout=260 if service == 'desktop_restart' else 60)
        action['outcome'] = 'issued'
    except (OSError, subprocess.SubprocessError) as exc:
        action['outcome'] = type(exc).__name__
        if service == 'desktop_restart' and not isinstance(exc, subprocess.TimeoutExpired):
            # CLI rejection does not transfer authority to start a stopped VM.
            # A full CLI deadline can expire before this process gets to see
            # the stopping transition. Preserve that bounded recovery handoff.
            if time.time() - now >= 240:
                action['outcome'] = 'deadline'
            else:
                state.pop('pending_restart', None)


def follow_restart(state, check, now):
    # Docker may complete only the stop half of a slow requested restart.
    # Never launch a manually stopped Desktop outside this bounded handoff.
    pending = state.get('pending_restart')
    if not pending:
        return
    elapsed = now - pending['at']
    if (not 0 <= elapsed <= 480 or check.get('session') not in (None, '', pending['session']) or
            check['state'] not in ('engine_down', 'desktop_stopping', 'engine_stopped', 'desktop_stopped')):
        del state['pending_restart']
    elif check['state'] == 'desktop_stopping' and check.get('session') == pending['session']:
        pending['stopping'] = True
    elif (check['state'] == 'engine_stopped' and elapsed >= 150 and
          (pending.get('stopping') or
           state.get('last_action', {}).get('outcome') in ('TimeoutExpired', 'deadline'))):
        del state['pending_restart']
        confirmation = observe()
        if (confirmation['state'] == 'engine_stopped' and
                confirmation.get('session') in (None, '', pending['session'])):
            issue(state, now, 'desktop_start', 'desktop', 'start', '--detach', '--timeout', '50')


def recover(state, now):
    check = observe()
    key = target(check)
    previous = state.get('observed_at', 0)
    state.update(observed_at=now, observation=check)
    follow_restart(state, check, now)
    if not key:
        state.pop('failure', None)
        if check['state'] in ('healthy', 'runner_running'):
            state['last_runner_ok'] = now
            if now >= state.get('retry_at', 0):
                state['attempts'] = 0
            if check['state'] == 'healthy':
                state['last_healthy'] = now
        return
    failure = state.get('failure', {})
    if failure.get('target') != key or not 0 <= now - previous <= MAX_GAP:
        failure = state['failure'] = {'target': key, 'since': now, 'samples': 0}
    failure['samples'] += 1
    engine = check['state'] == 'engine_down'
    if (now < state.get('retry_at', 0) or failure['samples'] < 3 or
            now - failure['since'] < (GRACE if engine else 2 * INTERVAL)):
        return
    confirm = observe()
    state['observation'] = confirm
    state.pop('failure', None)
    if target(confirm) != key:
        return
    attempts = min(state.get('attempts', 0) + 1, 4)
    state.update(attempts=attempts, retry_at=now + min(3600, COOLDOWN * 2 ** (attempts - 1)))
    if engine:
        state['pending_restart'] = {'at': now, 'session': confirm['session']}
        issue(state, now, 'desktop_restart', 'desktop', 'restart', '--detach', '--timeout', '240')
    else:
        issue(state, now, NAME, '--context', CONTEXT, 'container', 'start', confirm['container'])


def tick():
    path = STATE / 'status.json'
    state = read(path, {})
    try:
        recover(state, time.time())
    except Exception as exc:
        state.pop('failure', None)
        state.update(observed_at=time.time(), observation={'state': 'probe_error', 'error': type(exc).__name__})
    write_json(path, state)
    return state


def control(*args, check=True):
    return subprocess.run(['/bin/launchctl', *args], timeout=30, capture_output=True, check=check).returncode


def bootstrap(domain, plist):
    for _ in range(15):
        rc = control('bootstrap', domain, str(plist), check=False)
        if rc == 0:
            return
        if rc != 5:
            break
        time.sleep(1)
    raise RuntimeError('launchctl bootstrap failed with exit ' + str(rc))


def install():
    domain = 'gui/' + str(os.getuid())
    job = domain + '/' + LABEL
    control('print', domain)
    config = STATE / 'config.json'
    worker = read(HOME / '.local/share/biomerte-docker-services/config/runner.json', {}).get('worker_id')
    if not re.fullmatch(r'[A-Za-z0-9_.-]{1,128}', worker or ''):
        raise ValueError('Missing supervisor identity in runner.json')
    cfg = read(config, {'enabled': True, 'worker_id': worker})
    if cfg.get('worker_id') != worker:
        raise ValueError('Existing supervisor identity differs')
    source = Path(__file__).read_bytes()
    script = STATE / 'releases' / hashlib.sha256(source).hexdigest() / 'mac_docker_watchdog.py'
    path = HOME / 'Library/LaunchAgents' / (LABEL + '.plist')
    plist = plistlib.dumps(dict(Label=LABEL, ProgramArguments=[sys.executable, '-S', str(script), '--once'],
                               RunAtLoad=True, StartInterval=INTERVAL, ProcessType='Background',
                               EnvironmentVariables=dict(HOME=str(HOME), PATH='/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin'),
                               StandardOutPath='/dev/null', StandardErrorPath='/dev/null'))
    loaded = control('print', job, check=False) == 0
    old = path.read_bytes() if path.exists() else None
    if loaded and not old:
        raise RuntimeError('Existing LaunchAgent is missing its plist')
    if old == plist and loaded and script.exists() and script.read_bytes() == source and read(config) == cfg:
        return 'already_installed'
    if old:
        backup = STATE / 'backups' / str(time.time_ns())
        save(backup / path.name, old)
        if config.exists():
            save(backup / config.name, config.read_bytes())
    if not script.exists() or script.read_bytes() != source:
        save(script, source)
    if loaded:
        control('bootout', job)
    try:
        if not config.exists():
            write_json(config, cfg)
        save(path, plist)
        bootstrap(domain, path)
    except Exception:
        if old:
            save(path, old)
        elif path.exists():
            path.unlink()
        if loaded:
            bootstrap(domain, path)
        raise
    return 'installed'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--install', action='store_true')
    mode.add_argument('--check', action='store_true', help='Inspect only. No repairs or writes.')
    mode.add_argument('--once', action='store_true', help='One scheduled recovery pass')
    args = parser.parse_args()
    if sys.platform != 'darwin' or os.getuid() == 0:
        parser.error('Run as the logged-in Mac user')
    os.umask(0o077)
    if args.check:
        print(json.dumps({'observation': observe(), 'watchdog': read(STATE / 'status.json')}))
        return
    STATE.mkdir(mode=0o700, exist_ok=True, parents=True)
    with (STATE / 'watchdog.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        print(json.dumps({'status': install()} if args.install else tick()))


if __name__ == '__main__':
    main()
