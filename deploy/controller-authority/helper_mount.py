"""Stage, apply or roll back a scoped, installed checkpoint helper's standby mount."""
import argparse
import copy
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
import uuid
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / 'deploy/docker-services'), str(Path(__file__).resolve().parent)]
from biomerte.docker_services import DockerEngine, DockerError
from install import json_bytes, private_write
from standby_config import TARGET, prepare
from supervisor_upgrade import API, installed_layout, selected_engine

MARKER = 'org.biomerte.checkpoint-helper.staging'
JOURNAL = 'helper-upgrade.json'
IMAGE = re.compile(r'sha256:[0-9a-f]{64}\Z')


def installed_file(container):
    cfg = container['Config']
    args = (cfg.get('Entrypoint') or []) + (cfg.get('Cmd') or [])
    if ('biomerte.service_daemon' not in args or args.count('--role') != 1 or
            args[args.index('--role')+1:][:1] != ['helper'] or args.count('--config') != 1 or
            args[args.index('--config')+1:][:1] != ['/config/service.json']):
        raise ValueError('Expected the enrolled checkpoint helper using /config/service.json')
    mounts = [m for m in container['Mounts'] if m['Destination'] == '/config']
    if len(mounts) != 1 or mounts[0]['Type'] != 'bind':
        raise ValueError('Expected a private /config directory bind on this host')
    path = Path(mounts[0]['Source']) / 'service.json'
    if path.is_symlink() or not path.is_file():
        raise ValueError('Expected an installed regular service.json on this host')
    return path


def target_matches(mount, spec):
    source = mount.get('Name') if spec['Type'] == 'volume' else mount.get('Source')
    return (mount['Destination'] == TARGET and mount['Type'] == spec['Type'] and
            source == spec['Source'] and mount.get('RW') is True)


def inputs(bundle, original):
    values = {}
    for name in ('service.json', 'manifest.json', 'host-settings.json', 'helper-mount.json'):
        path = bundle / name
        if not stat.S_ISREG(path.lstat().st_mode) or path.stat().st_mode & 0o077:
            raise ValueError('Expected private, regular standby configuration files')
        values[name] = json.loads(path.read_bytes())
    mount = values['helper-mount.json']
    source_key = {'bind':'source', 'volume':'volume'}.get(mount.get('Type'))
    if not source_key or mount.get('ReadOnly') is not False or not isinstance(original.get('worker_id'), str) or not original['worker_id']:
        raise ValueError('Missing physical helper identity or supported standby mount')
    expected = prepare(original, values['manifest.json'], values['host-settings.json'],
                       **{source_key:mount['Source']})
    if expected != values:
        raise ValueError('Standby bundle differs from this enrolled helper or authority binding')
    return mount


def create_plan(container, image_id, spec, token):
    desired = copy.deepcopy(container['Config'])
    desired['Image'] = image_id
    if desired.get('Hostname') == container['Id'][:12]:
        desired.pop('Hostname')
    desired['Labels'] = dict(desired.get('Labels') or {}, **{MARKER:token})
    desired, extra = installed_layout(container, desired, {})
    if desired['HostConfig'].get('AutoRemove'):
        raise ValueError('An auto-removing helper cannot retain its original container for rollback')
    found = False
    for m in container['Mounts']:
        path = Path(m['Destination'])
        if path == Path(TARGET):
            if not target_matches(m, spec):
                raise ValueError('Existing helper standby mount conflicts with the staged store')
            found = True
        elif Path(TARGET) in path.parents or path in Path(TARGET).parents:
            raise ValueError('Standby mount overlaps an existing helper mount')
        elif (m['Type'] == spec['Type'] and
              (m.get('Name') if spec['Type'] == 'volume' else m.get('Source')) == spec['Source']):
            raise ValueError('Standby source already serves another helper mount')
    if not found:
        desired['HostConfig'].setdefault('Mounts', [])
        desired['HostConfig']['Mounts'] = (desired['HostConfig']['Mounts'] or []) + [spec]
    return desired, extra


def digest(body):
    return hashlib.sha256(body).hexdigest()


def saved(bundle, record):
    private_write(str(bundle / JOURNAL), json_bytes(record))


def update_config(path, before, after):
    # Preserve identity and mode of the originally mounted file across atomic replacement.
    current = path.read_bytes()
    if current == after:
        return
    if current != before:
        raise RuntimeError('Installed helper configuration changed independently')
    meta = path.stat()
    fd, tmp = tempfile.mkstemp(prefix='.standby-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as out:
            if (meta.st_uid, meta.st_gid) != (os.geteuid(), os.getegid()):
                os.fchown(out.fileno(), meta.st_uid, meta.st_gid)
            os.fchmod(out.fileno(), stat.S_IMODE(meta.st_mode))
            out.write(after)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, path)
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def container_call(engine, method, cid, action, data=None):
    return engine.request(method, API+'containers/'+quote(cid, safe='')+action, data)


def policy(engine, container, value):
    if container['HostConfig'].get('RestartPolicy') != value:
        container_call(engine, 'POST', container['Id'], '/update', {'RestartPolicy':value})


def rename(engine, cid, name):
    container_call(engine, 'POST', cid, '/rename?name='+quote(name, safe=''))


def running(container):
    state = container['State']
    if any(state.get(key) for key in ('Restarting', 'Paused', 'Dead', 'RemovalInProgress')):
        raise RuntimeError('Helper is not in a stable running or stopped state')
    return bool(state['Running'])


def verified_candidate(engine, rec):
    candidate = engine.inspect(rec.get('candidate') or rec['staging'])
    if candidate and ((candidate['Config'].get('Labels') or {}).get(MARKER) != rec['token'] or
                      candidate['Image'] != rec['image'] or installed_file(candidate) != Path(rec['config'])):
        raise RuntimeError('Staged helper identity changed')
    return candidate


def before_after(bundle, rec):
    before = (bundle / 'service.previous.json').read_bytes()
    after = (bundle / 'service.json').read_bytes()
    if digest(before) != rec['before'] or digest(after) != rec['after']:
        raise RuntimeError('Private staging files changed after inspection')
    return before, after


def stage(engine, bundle, name, original, image):
    old = installed_file(original)
    before = old.read_bytes()
    spec = inputs(bundle, json.loads(before))
    if spec['Type'] == 'volume':
        volume = engine.request('GET', API+'volumes/'+quote(spec['Source'], safe=''))
        if volume.get('Name') != spec['Source']:
            raise RuntimeError('Expected a previously provisioned private volume')
    elif not Path(spec['Source']).is_dir():
        raise RuntimeError('Expected the existing private standby bind directory')
    image = image or original['Image']
    if not IMAGE.fullmatch(image) or not engine.image(image):
        raise ValueError('Helper image must be an installed immutable Docker image ID')
    token = uuid.uuid4().hex
    desired, extra = create_plan(original, image, spec, token)
    rec = dict(name=name, old=original['Id'], image=image, token=token,
               staging=name+'-standby-'+token[:12], backup=name+'-previous-'+token[:12],
               running=running(original), policy=original['HostConfig'].get('RestartPolicy') or {'Name':'no'},
               config=str(old), phase='creating', before=digest(before),
               after=digest((bundle / 'service.json').read_bytes()), mount=spec, extra=extra,
               plan=digest(json_bytes([desired, extra])))
    private_write(str(bundle / 'service.previous.json'), before)
    saved(bundle, rec)
    rec['candidate'] = engine.request('POST', API+'containers/create?name='+rec['staging'], desired)['Id']
    candidate = verified_candidate(engine, rec)
    if (not candidate or running(candidate) or
            not any(target_matches(m, spec) for m in candidate['Mounts'])):
        raise RuntimeError('Docker did not stage the requested writable standby mount')
    rec['phase'] = 'staged'
    saved(bundle, rec)


def rollback(engine, bundle, rec):
    before, after = before_after(bundle, rec)
    old = engine.inspect(rec['old'])
    current = engine.inspect(rec['name'])
    candidate = verified_candidate(engine, rec)
    if not old or installed_file(old) != Path(rec['config']):
        raise RuntimeError('Original enrolled helper is unavailable')
    if current and current['Id'] not in {old['Id'], (candidate or {}).get('Id')}:
        raise RuntimeError('Another container acquired the enrolled helper name')
    path = Path(rec['config'])
    if rec['phase'] in ('creating', 'staged'):
        # Stage never stopped the incumbent or edited its file. Respect newer operator decisions.
        if candidate:
            if current and current['Id'] == candidate['Id']:
                raise RuntimeError('Staged helper was independently moved into service')
            container_call(engine, 'DELETE', candidate['Id'], '')
    else:
        if path.read_bytes() not in (before, after):
            raise RuntimeError('Installed helper configuration changed independently')
        # Keep a later operator stop in effect even when the original had been running.
        if rec['phase'] == 'applied' and candidate and not running(candidate):
            rec['running'] = False
            rec['policy'] = candidate['HostConfig']['RestartPolicy']
            rec['phase'] = 'rolling_back'
            saved(bundle, rec)
        if candidate:
            container_call(engine, 'DELETE', candidate['Id'], '?force=1')
        update_config(path, after, before)
        if old['Name'].lstrip('/') != rec['name']:
            rename(engine, old['Id'], rec['name'])
        policy(engine, old, rec['policy'])
        if rec['running'] and not running(old):
            container_call(engine, 'POST', old['Id'], '/start')
    rec['phase'] = 'rolled_back'
    saved(bundle, rec)


def apply(engine, bundle, rec):
    if rec['phase'] not in ('staged','applied'):
        raise RuntimeError('Interrupted helper replacement; run rollback with the original bundle')
    old = engine.inspect(rec['old'])
    current = engine.inspect(rec['name'])
    candidate = verified_candidate(engine, rec)
    before, after = before_after(bundle, rec)
    if not old or not current or not candidate or not any(target_matches(m, rec['mount']) for m in candidate['Mounts']):
        raise RuntimeError('Enrolled or staged helper is unavailable')
    path = installed_file(old)
    if str(path) != rec['config'] or inputs(bundle, json.loads(before)) != rec['mount']:
        raise RuntimeError('Staged helper scope changed')
    if rec['phase'] == 'applied':
        if current['Id'] != candidate['Id'] or path.read_bytes() != after:
            raise RuntimeError('Installed helper changed after replacement')
        return
    desired = create_plan(old, rec['image'], rec['mount'], rec['token'])
    if (digest(json_bytes(desired)) != rec['plan'] or current['Id'] != old['Id']
            or running(old) != rec['running'] or running(candidate)
            or old['HostConfig'].get('RestartPolicy') != rec['policy'] or path.read_bytes() != before):
        raise RuntimeError('Enrolled helper changed after staging')
    rec['phase'] = 'applying'
    saved(bundle, rec)
    try:
        # A retained backup using "always" must not re-register after a daemon reboot.
        policy(engine, old, {'Name':'no','MaximumRetryCount':0})
        if rec['running']:
            container_call(engine, 'POST', old['Id'], '/stop?t=10')
        update_config(path, before, after)
        rename(engine, old['Id'], rec['backup'])
        rename(engine, candidate['Id'], rec['name'])
        for network, endpoint in rec['extra']:
            engine.request('POST', API+'networks/'+quote(network, safe='')+'/connect',
                           {'Container':candidate['Id'], 'EndpointConfig':endpoint})
        if rec['running']:
            container_call(engine, 'POST', candidate['Id'], '/start')
        if running(engine.inspect(candidate['Id'])) != rec['running']:
            raise RuntimeError('Replacement did not retain its enrolled running state')
        rec['phase'] = 'applied'
        saved(bundle, rec)
    except Exception:
        rollback(engine, bundle, rec)
        raise RuntimeError('Helper replacement failed and the original was restored') from None


def operate(engine, action, bundle, name, image=None):
    if not re.fullmatch('[a-zA-Z0-9][a-zA-Z0-9_.-]*', name) or bundle.is_symlink() or bundle.stat().st_mode & 0o077:
        raise ValueError('Expected an enrolled container name and private standby bundle')
    initial = engine.inspect(name)
    journal = bundle / JOURNAL
    # The installed /config directory serializes upgrades from distinct staging directories.
    if journal.exists():
        rec = json.loads(journal.read_bytes())
        if name != rec['name']:
            raise RuntimeError('Staging record belongs to another helper')
        initial = engine.inspect(rec['old'])
    if not initial:
        raise RuntimeError('Original enrolled helper is unavailable')
    lock = installed_file(initial).parent / '.controller-helper-upgrade.lock'
    with os.fdopen(os.open(lock, os.O_CREAT | os.O_RDWR, 0o600), 'r+') as out:
        fcntl.flock(out, fcntl.LOCK_EX)
        if not journal.exists():
            if action != 'stage' or (engine.inspect(name) or {}).get('Id') != initial['Id']:
                raise RuntimeError('Stage this exact enrolled helper before applying or rolling back')
            stage(engine, bundle, name, initial, image)
        else:
            rec = json.loads(journal.read_bytes())
            if rec['name'] != name or rec['old'] != initial['Id'] or image and image != rec['image']:
                raise RuntimeError('Staging record belongs to a different helper or image')
            if action == 'apply':
                apply(engine, bundle, rec)
            elif action == 'rollback' and rec['phase'] != 'rolled_back':
                rollback(engine, bundle, rec)
            elif action == 'stage' and rec['phase'] != 'staged':
                raise RuntimeError('Use the existing helper record to apply or roll back')
        state = json.loads(journal.read_bytes())
        return {k:state[k] for k in ('name','old','phase','running','image')}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('stage','apply','rollback'))
    parser.add_argument('--name', required=True)
    parser.add_argument('--bundle', required=True, type=Path)
    parser.add_argument('--image', help='Installed immutable helper image ID; defaults to the enrolled image')
    engine = parser.add_mutually_exclusive_group()
    engine.add_argument('--docker', default=shutil.which('docker') or '/usr/local/bin/docker')
    engine.add_argument('--socket', help='Local Docker socket when using the pinned Python runtime on an older host')
    args = parser.parse_args()
    if args.socket:
        engine = DockerEngine(args.socket, timeout=45)
        version = engine.version()['ApiVersion']
        if not re.fullmatch(r'[0-9]+\.[0-9]+', version):
            raise RuntimeError('Cannot select the local Docker Engine API version')
        engine.api_prefix = '/v'+version+'/'
    else:
        engine = selected_engine(args.docker)
    try:
        result = operate(engine, args.action, args.bundle.absolute(), args.name, args.image)
    except DockerError as error:
        raise SystemExit('Docker refused the helper operation (HTTP %s)' % getattr(error, 'status', 'unknown')) from None
    print(json.dumps(result))


if __name__ == '__main__':
    main()
