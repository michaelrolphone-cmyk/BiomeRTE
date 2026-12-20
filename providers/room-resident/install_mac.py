"""Install a dedicated, per-user, restartable room service."""
from pathlib import Path
import os
import plistlib
import subprocess
import sys

ROOT=Path(__file__).resolve().parent
BASE=Path.home()/'.local/share/biome-room'
NAME='org.biomerte.room.resident'

def main():
    if sys.platform!='darwin': raise SystemExit('macOS LaunchAgent only')
    os.umask(0o077)
    agent=Path.home()/'Library/LaunchAgents'/(NAME+'.plist')
    agent.parent.mkdir(exist_ok=True,parents=True)
    log=BASE/'log'
    log.mkdir(exist_ok=True,parents=True)
    user='gui/'+str(os.getuid())
    def launch(*args,check=True):
        return subprocess.run(['/bin/launchctl',*args],stdout=subprocess.DEVNULL,check=check)
    exists=launch('print',user+'/'+NAME,check=False).returncode==0
    if '--stop' in sys.argv:
        if exists: launch('bootout',user+'/'+NAME)
        agent.unlink(missing_ok=True)
        return
    if not (ROOT/'node_modules/three/build/three.module.js').is_file():
        subprocess.run(['npm','ci','--no-audit','--no-fund'],cwd=ROOT,check=True)
    from biome_cycle import Cycle
    from biomerte.app import Application
    config=dict(Label=NAME,ProgramArguments=[sys.executable,'-B','-u',str(ROOT/'server.py')],
        WorkingDirectory=str(ROOT),EnvironmentVariables=dict(PATH='/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin'),
        RunAtLoad=True,KeepAlive=True,ThrottleInterval=15,ProcessType='Background',
        StandardOutPath=str(log/'resident.log'),StandardErrorPath=str(log/'resident.err'))
    if exists: launch('bootout',user+'/'+NAME)
    tmp=agent.with_suffix('.tmp')
    tmp.write_bytes(plistlib.dumps(config))
    tmp.replace(agent)
    launch('bootstrap',user,str(agent))

if __name__=='__main__': main()
