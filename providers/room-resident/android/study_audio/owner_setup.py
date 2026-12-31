#!/usr/bin/env python3
"""One deliberate owner setup, never invoked by the study or supervisor."""
import argparse
import hashlib
import json
import os
import re
import secrets
import subprocess
from pathlib import Path

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--adb",type=Path,required=True)
    p.add_argument("--serial",required=True,help="exact dedicated device, not default device")
    p.add_argument("--apk",type=Path,required=True)
    p.add_argument("--apk-sha256",required=True)
    p.add_argument("--mode",choices=("neutral","production"),required=True)
    p.add_argument("--package",choices=("com.zhiliaoapp.musically","com.ss.android.ugc.trill"))
    p.add_argument("--config",type=Path,required=True)
    p.add_argument("--owner-approved-consent-prompt",action="store_true",required=True)
    a=p.parse_args()
    if a.config.exists():p.error("config exists; stop prior consent/session explicitly first")
    if hashlib.sha256(a.apk.read_bytes()).hexdigest()!=a.apk_sha256:p.error("APK hash mismatch")
    helper="org.biomerte.room.studyaudioneutral" if a.mode=="neutral" else "org.biomerte.room.studyaudio"
    target=helper if a.mode=="neutral" else a.package
    if target is None:p.error("production requires exact measured package")
    def adb(*args):
        r=subprocess.run([str(a.adb),"-s",a.serial,*args],capture_output=True,text=True,timeout=30)
        if r.returncode:raise RuntimeError("dedicated Android command failed")
        return r.stdout.strip()
    if adb("get-state")!="device":p.error("dedicated device unavailable")
    adb("install","-r",str(a.apk))
    rows=adb("shell","pm","list","packages","-U",target).splitlines()
    match=[re.fullmatch(r"package:"+re.escape(target)+r" uid:(\d+)",line.strip()) for line in rows]
    match=[x for x in match if x]
    if len(match)!=1:p.error("exact installed UID unavailable")
    uid=int(match[0].group(1))
    token=secrets.token_hex(32);name="roomstudy_"+secrets.token_hex(16)
    port=int(adb("forward","tcp:0","localabstract:"+name))
    try:
        a.config.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        fd=os.open(a.config,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
        with os.fdopen(fd,"w") as f:json.dump(dict(adb=str(a.adb.resolve()),serial=a.serial,uid=uid,package=target,port=port,token=token,socket=name,helper=helper),f)
        component=helper+"/org.biomerte.room.studyaudio.ConsentActivity"
        adb("shell","am","start","-n",component,"--es","package",target,"--es","token",token,"--es","socket",name)
    except BaseException:
        a.config.unlink(missing_ok=True);adb("forward","--remove","tcp:"+str(port));raise
    print("Owner must approve the Android Record Audio permission and MediaProjection dialog; actual access not yet verified.")
if __name__=="__main__":main()
