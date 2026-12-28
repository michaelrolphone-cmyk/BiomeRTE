"""Install the resident and verify the browser assets through each active listener."""
import http.client
import json
import os
from pathlib import Path
import plistlib
import re
import ssl
import subprocess
import sys
import time

import lan
from browser_page import BUNDLER, owner_page

ROOT = Path(__file__).resolve().parent
BASE = Path.home()/'.local/share/biome-room'
NAME = 'org.biomerte.room.resident'


def launch(*args, check=True):
    return subprocess.run(['/bin/launchctl', *args], capture_output=True, check=check)


def enrolled(user):
    return launch('print', user+'/'+NAME, check=False).returncode == 0


def load_agent(user, agent):
    # bootout can return before launchd has released the old label and sockets.
    # Reconcile after every attempt. Never unload a successful replacement.
    last = None
    for delay in (0, 1, 2, 4, 8, 12):
        time.sleep(delay)
        if enrolled(user):
            continue
        last = launch('bootstrap', user, str(agent), check=False)
        if not last.returncode or enrolled(user):
            return
    reason = last.stderr.decode(errors='replace') if last else 'old service still stopping'
    raise RuntimeError('Unable to load resident LaunchAgent. '+reason)


def verify_assets(connect, attempts=30):
    # Static files change on disk immediately. Each Python process keeps its
    # own routing table in memory, so a successful GET / alone proves little.
    expected = {path: owner_page() if path == '/' else (ROOT/'web'/path[1:]).read_bytes()
                for path in sorted(lan.PUBLIC)}
    for attempt in range(attempts):
        conn = connect()
        try:
            for path, body in expected.items():
                conn.request('GET', path)
                response = conn.getresponse()
                if response.status != 200 or response.read() != body:
                    raise OSError(f'{path} returned HTTP {response.status} or stale content')
                if path.endswith('.js') and response.headers.get_content_type() not in (
                        'application/javascript', 'text/javascript'):
                    raise OSError(f'{path} is not served as JavaScript')
            return
        except (OSError, http.client.HTTPException) as exc:
            if attempt + 1 == attempts:
                raise RuntimeError(f'Room browser check failed on {conn.host}: {exc}') from exc
            time.sleep(1)
        finally:
            conn.close()


def restart(target,timeout=45):
    # The old server may keep answering for several seconds while draining.
    def pid():
        result = launch('print', target, check=False)
        match = re.search(rb'(?m)^\s*pid = (\d+)$', result.stdout)
        return match[1] if match else None

    old = pid()
    if old:
        launch('kill', 'SIGTERM', target)
    for _ in range(timeout):
        current = pid()
        if current and current != old:
            return
        time.sleep(1)
    raise RuntimeError(f'No replacement process started for {target}')


def refresh_browser(user):
    verify_assets(lambda: http.client.HTTPConnection(*lan.UPSTREAM, timeout=3))
    target = user + '/' + lan.LABEL
    if launch('print', target, check=False).returncode:
        return  # Wi-Fi access is optional. Never enable it during an update.
    plist = Path.home()/'Library/LaunchAgents'/(lan.LABEL+'.plist')
    args = plistlib.loads(plist.read_bytes())['ProgramArguments']
    if len(args) != 4 or args[1:3] != [str(ROOT/'lan.py'), '--pin']:
        raise RuntimeError('Room Wi-Fi listener has a different source or network pin. '
                           'Review the existing installation before restarting it.')
    try:
        address, _, _ = lan.pinned_network(lan.DATA, args[3])
    except (OSError, ValueError) as exc:
        raise RuntimeError('Room Wi-Fi network pin changed. Review the existing installation.') from exc
    # Keep the existing network pin, TLS identity, browser pairing and phone.
    restart(target)
    context = ssl.create_default_context(cafile=str(lan.DATA/'lan/room.crt'))
    verify_assets(lambda: http.client.HTTPSConnection(str(address.ip), lan.PORT,
                                                      timeout=4, context=context))


def resident_args(previous,requested):
    # An ordinary application update must not silently start a second,
    # legacy simulation against the read replica of an existing host.
    hosted=requested or '--execution-host' in previous.get('ProgramArguments',[])
    return [sys.executable,'-B','-u',str(ROOT/'server.py')]+(['--execution-host'] if hosted else [])


def verify_execution(data,timeout=600):
    key=(data/'owner.token').read_text().strip()
    until=time.monotonic()+timeout
    while time.monotonic()<until:
        conn=http.client.HTTPConnection(*lan.UPSTREAM,timeout=5)
        try:
            conn.request('GET','/api/execution',headers={'Authorization':'Bearer '+key})
            response=conn.getresponse()
            if response.status!=200:
                raise RuntimeError('Owner execution endpoint unavailable')
            row=json.loads(response.read())
            if row.get('failure'):
                raise RuntimeError('Execution service rejected its origin')
            head=row['authority']
            if (head['active'] and head['sequence']>0 and
                    row['observed'].get('sequence')==head['sequence']):
                return
        finally:
            conn.close()
        time.sleep(1)
    raise RuntimeError('No verified execution boundary after restart')


def main():
    if sys.platform != 'darwin':
        raise SystemExit('macOS LaunchAgent only')
    os.umask(0o077)
    agent = Path.home()/'Library/LaunchAgents'/(NAME+'.plist')
    agent.parent.mkdir(exist_ok=True, parents=True)
    log = BASE/'log'
    log.mkdir(exist_ok=True, parents=True)
    user = 'gui/'+str(os.getuid())
    exists = enrolled(user)
    if '--stop' in sys.argv:
        if exists:
            launch('bootout', user+'/'+NAME)
        agent.unlink(missing_ok=True)
        return
    if not BUNDLER.is_file() or not (ROOT/'node_modules/three/build/three.module.js').is_file():
        subprocess.run(['npm', 'ci', '--no-audit', '--no-fund'], cwd=ROOT, check=True)
    # Validate imports before touching an already running process.
    import server
    from biome_cycle import Cycle
    from biomerte.app import Application
    for path in lan.PUBLIC:
        if not (ROOT/'web'/(path[1:] or 'index.html')).is_file():
            raise RuntimeError(f'Missing Room browser asset {path}')
    owner_page()
    previous=plistlib.loads(agent.read_bytes()) if agent.exists() else {}
    args=resident_args(previous,'--execution-host' in sys.argv)
    hosted='--execution-host' in args
    if hosted:
        from execution_service import Service
        from execution_sources import stage
        from execution_authority import verify_prior
        with stage() as (_,_,source):
            verify_prior(BASE/'data'/'execution'/'authority.sqlite',source)
    def verify():
        refresh_browser(user)
        if hosted:
            verify_execution(BASE/'data')
    config = dict(
        Label=NAME, ProgramArguments=args,
        WorkingDirectory=str(ROOT), EnvironmentVariables=dict(
            PATH='/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin'),
        # The resident launches Chrome for interactive live video. Background
        # scheduling also throttles the renderer and its GPU helpers.
        RunAtLoad=True, KeepAlive=True, ThrottleInterval=15,
        StandardOutPath=str(log/'resident.log'), StandardErrorPath=str(log/'resident.err'))
    if hosted:config['ExitTimeOut']=660
    if agent.exists() and previous.get('Label') != NAME:
        raise RuntimeError('Existing LaunchAgent has a different label')
    if exists and agent.is_file() and plistlib.loads(agent.read_bytes()) == config:
        # Let the existing KeepAlive agent drain its renderer and restart.
        restart(user+'/'+NAME,timeout=675 if hosted else 45)
        verify()
        return
    if exists:
        launch('bootout', user+'/'+NAME)
    tmp = agent.with_suffix('.tmp')
    tmp.write_bytes(plistlib.dumps(config))
    tmp.replace(agent)
    load_agent(user, agent)
    verify()


if __name__ == '__main__':
    main()
