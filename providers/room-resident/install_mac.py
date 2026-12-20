"""Install a dedicated per-user LaunchAgent and allow asynchronous shutdown."""
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import time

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
    if not (ROOT/'node_modules/three/build/three.module.js').is_file():
        subprocess.run(['npm', 'ci', '--no-audit', '--no-fund'], cwd=ROOT, check=True)
    # Validate imports before touching an already running process.
    from biome_cycle import Cycle
    from biomerte.app import Application
    config = dict(
        Label=NAME, ProgramArguments=[sys.executable, '-B', '-u', str(ROOT/'server.py')],
        WorkingDirectory=str(ROOT), EnvironmentVariables=dict(
            PATH='/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin'),
        RunAtLoad=True, KeepAlive=True, ThrottleInterval=15, ProcessType='Background',
        StandardOutPath=str(log/'resident.log'), StandardErrorPath=str(log/'resident.err'))
    if agent.exists() and plistlib.loads(agent.read_bytes()).get('Label') != NAME:
        raise RuntimeError('Existing LaunchAgent has a different label')
    if exists and agent.is_file() and plistlib.loads(agent.read_bytes()) == config:
        # Let the existing KeepAlive agent drain its renderer and restart.
        launch('kill', 'SIGTERM', user+'/'+NAME)
        return
    if exists:
        launch('bootout', user+'/'+NAME)
    tmp = agent.with_suffix('.tmp')
    tmp.write_bytes(plistlib.dumps(config))
    tmp.replace(agent)
    load_agent(user, agent)


if __name__ == '__main__':
    main()
