"""Owner-only installer for a fixed, reviewed private Android profile."""
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import threading
import time

SCRIPT=Path(__file__).resolve().parent/'android/play_avd.py'
LOCK=threading.Lock()


class Setup:
    def __init__(self,data):
        self.data=Path(data)
        self.root=self.data.parent/'play-phone'
        self.terms=self.root/'sdk-terms.txt'
        self.progress=self.root/'setup.json'
        self.apk=self.data/'room.apk'
        self.version=None
        if (self.terms.is_file() and self.apk.is_file() and SCRIPT.is_file()
                and 30000<self.terms.stat().st_size<100000):
            self.version=self.digest()

    def digest(self):
        return hashlib.sha256(self.terms.read_bytes()+SCRIPT.read_bytes()+self.apk.read_bytes()).hexdigest()

    def public(self):
        if not self.version: return None
        state=dict(version=self.version,state='ready',message='A separate Android phone with Google Play is available for testing.')
        try: record=json.loads(self.progress.read_text())
        except (OSError,ValueError):return state
        if record.get('version')!=self.version:return state
        if record.get('state')=='installing' and time.time()-record.get('stamp',0)>5400:
            return dict(state,state='failed',message='Setup did not finish. Check the Mac before retrying.')
        return {k:record[k] for k in ('version','state','message')}

    def save(self,state,message):
        payload=dict(version=self.version,state=state,message=message,stamp=time.time())
        tmp=self.progress.with_suffix('.'+secrets.token_hex(6)+'.tmp')
        with tmp.open('x') as fp: json.dump(payload,fp)
        tmp.replace(self.progress)

    def request(self,decision):
        with LOCK:
            if (not self.version or decision!={'accept':True,'version':self.version} or
                    decision.get('accept') is not True or self.version!=self.digest()
                    or self.public()['state'] not in ('ready','failed')):
                raise ValueError('Review the current agreements and phone status')
            self.save('installing','Preparing the Android SDK on your Mac…')
            try:
                with (self.root/'setup.log').open('ab') as log:
                    subprocess.Popen([sys.executable,'-B',str(Path(__file__).resolve()),str(self.data),self.version],
                                     stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,
                                     start_new_session=True,close_fds=True)
            except OSError as e:
                self.save('failed','Could not start setup. Check the Mac.')
                raise ValueError('Setup failed') from e

    def install(self,version):
        # This background process carries only an owner-approved fixed version.
        # All arguments are local constants. No browser input becomes a command.
        if not self.version or self.version!=version or self.public()['state']!='installing':
            raise ValueError('Approval expired')
        common=['--sdk',str(self.root/'sdk'),'--apk',str(self.apk),'--data',str(self.data)]
        steps=[
            ('prepare',['--accept-sdk-terms'],'Downloading the SDK and Android system image…'),
            ('verify',[],'Checking Android, Google Play services, the Store and Room app…'),
            ('install',['--replace-docker'],'Connecting the verified Play phone…')]
        for step,flags,description in steps:
            self.save('installing',description)
            try:
                if self.digest()!=version:raise ValueError('Installer changed')
                subprocess.run([sys.executable,'-B',str(SCRIPT),step,*common,*flags],check=True,
                               stdin=subprocess.DEVNULL)
            except (OSError,ValueError,subprocess.CalledProcessError):
                self.save('failed','Setup stopped during '+step+'. Check the private play-phone/setup.log on the Mac.')
                return
        self.save('active','Google Play phone connected. Finish Google sign-in privately on the Mac.')


if __name__=='__main__':
    os.umask(0o077)
    Setup(Path(sys.argv[1])).install(sys.argv[2])
