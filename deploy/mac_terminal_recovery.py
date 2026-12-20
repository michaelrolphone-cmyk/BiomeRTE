#!/usr/bin/env python3
"""Run the existing Mac terminal worker without importing site if its daemon stalls."""
import argparse
import fcntl
import json
import math
import os
from pathlib import Path
import plistlib
import pwd
import re
import subprocess
import sys
import tempfile
import time

HOME = Path.home()
ROOT = HOME / '.local/share/biome-mac-terminal'
STATE = HOME / '.local/share/biomerte-terminal-recovery'
PYTHON = str(HOME / 'miniconda3/bin/python3')
PROVIDER = str(ROOT / 'mac_provider.py')
LABEL = 'org.biomerte.mac-terminal'
AGENT = LABEL + '-recovery'
DAEMON = Path('/Library/LaunchDaemons') / (LABEL + '.plist')
STALE = 120


def launch(*args):
    return subprocess.run(['/bin/launchctl', *args], timeout=10, check=True,
                          capture_output=True, text=True).stdout


def replace(path, raw):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


def read(name):
    return json.loads((ROOT / name).read_text())


def check():
    """Read only. Unknown enrollment, stale identity or maintenance stops block launch."""
    if (STATE / 'paused').exists() or (ROOT / 'paused').exists():
        return 'paused'
    launch('print', 'gui/' + str(os.getuid()))
    disabled = launch('print-disabled', 'system')
    if re.search(r'"' + re.escape(LABEL) + r'"\s*=>\s*(true|disabled)', disabled):
        return 'daemon_disabled'
    job = launch('print', 'system/' + LABEL)
    if not (re.search(r'(?m)^\s*state = running\s*$', job) and re.search(r'(?m)^\s*pid = [1-9]\d*\s*$', job)):
        return 'daemon_not_running'
    spec = plistlib.loads(DAEMON.read_bytes())
    if (DAEMON.stat().st_uid != 0 or spec.get('Label') != LABEL or
            spec.get('UserName') != pwd.getpwuid(os.getuid()).pw_name or
            spec.get('ProgramArguments') != ['/usr/bin/caffeinate', '-is', PYTHON, PROVIDER, 'worker']):
        return 'daemon_changed'
    manifest = read('terminal-manifest.json')
    offers = manifest.get('offers', [])
    adapter = [PYTHON, '-S', str(ROOT / 'terminal_adapter.py')]
    if (not manifest.get('site') or manifest.get('realm') != 'site' or manifest.get('enabled', True) is not True
            or len(offers) != 1 or offers[0].get('contract') != 'host.terminal.run:1'
            or offers[0].get('service') != 'terminal' or offers[0].get('argv') != adapter
            or offers[0].get('acknowledge_argv') != adapter + ['--acknowledge']):
        return 'manifest_changed'
    health = read('health.json')
    node = read('identity/node.json')['node']
    if (not node or health.get('provider') != node or not offers[0].get('resource')
            or health.get('resource') != offers[0]['resource'] or health.get('state') != 'online'):
        return 'identity_or_state_changed'
    if not all((ROOT / p).is_file() for p in ('mac_provider.py', 'terminal_adapter.py', 'worker.sqlite')):
        return 'missing_worker'
    # Check the same existing inode as run_worker. Never create or remove its lock.
    with (ROOT / 'worker.lock').open('r+') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 'worker_active'
        last = health['last_poll']
        if not math.isfinite(last) or last <= 0 or time.time() - last < STALE:
            return 'poll_not_stale'
    return 'eligible'


def observe():
    try:
        return check()
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError,
            AttributeError, plistlib.InvalidFileException) as exc:
        return 'unavailable_' + type(exc).__name__


def run():
    state = observe()
    if state == 'eligible':
        state = observe()
    replace(STATE / 'status.json', json.dumps(dict(state=state, at=time.time())).encode())
    if state == 'eligible':
        # Preserve the original worker's lock, fencing, receipts and credentials.
        # run_worker obtains the exclusive lock again before accessing the ledger.
        os.chdir(ROOT)
        os.environ.pop('BIOME_MAC_GATEWAY_STATE', None)
        os.execv(PYTHON, [PYTHON, '-BS', PROVIDER, 'worker'])


def install():
    domain = 'gui/' + str(os.getuid())
    launch('print', domain)
    script = STATE / 'mac_terminal_recovery.py'
    path = HOME / 'Library/LaunchAgents' / (AGENT + '.plist')
    plist = plistlib.dumps(dict(Label=AGENT, ProgramArguments=[PYTHON, '-BS', str(script), '--once'],
                               WorkingDirectory=str(ROOT), RunAtLoad=True, StartInterval=30,
                               EnvironmentVariables=dict(HOME=str(HOME), PYTHONUNBUFFERED='1',
                                   PATH=str(Path(PYTHON).parent) + ':/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin'),
                               StandardOutPath=str(ROOT / 'worker.log'),
                               StandardErrorPath=str(ROOT / 'worker-error.log')))
    if path.exists() and path.read_bytes() != plist:
        raise RuntimeError('Existing recovery LaunchAgent differs. Left it in place.')
    source = Path(__file__).read_bytes()
    if not script.exists() or script.read_bytes() != source:
        if script.exists():
            replace(STATE / 'previous.py', script.read_bytes())
        replace(script, source)
    if not path.exists():
        replace(path, plist)
    try:
        launch('print', domain + '/' + AGENT)
    except subprocess.CalledProcessError:
        launch('bootstrap', domain, str(path))
    return AGENT


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--install', action='store_true')
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--once', action='store_true')
    args = parser.parse_args()
    if sys.platform != 'darwin' or os.getuid() == 0:
        parser.error('Run as the logged-in Mac user')
    os.umask(0o077)
    if args.install:
        print(install())
    elif args.check:
        print(json.dumps({'state': observe()}))
    else:
        run()


if __name__ == '__main__':
    main()
