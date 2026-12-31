"""Read-only Android and host profile. No screenshots, hierarchy, input or Room calls.

python3 benchmarks/android_runtime_profile.py --adb "$ANDROID_HOME/platform-tools/adb" \
    --serial emulator-5580 --samples 3 --interval 2 --package com.zhiliaoapp.musically

Use --package org.biomerte.probe on an isolated guest. Optional --solver-pid
and --llm-pid are repeatable for workers with generic executable names.
Host CPU percentages are ps estimates, not instantaneous load. Android CPU
comes from dumpsys cpuinfo's own time window. ANR counts are in the retained
events ring only. Missing metrics remain null or absent.
"""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import time


def read(*args, timeout=8):
    env = {k:v for k,v in os.environ.items() if k not in (
        'ADB_SERVER_SOCKET','ANDROID_ADB_SERVER_ADDRESS','ANDROID_ADB_SERVER_PORT','ANDROID_SERIAL')}
    try:
        result = subprocess.run(args, capture_output=True, timeout=timeout, env=dict(env, LC_ALL='C'))
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout.decode(errors='replace') if result.returncode==0 else None


def field(pattern, text, cast=str):
    match = re.search(pattern, text or '', re.M)
    return cast(match[1]) if match else None


def pressure(text):
    return {name:float(avg) for name,avg in re.findall(r'(?m)^(some|full) avg10=([0-9]+(?:\.[0-9]+)?)',text)}


def memory(text):
    return {k:int(v) for k,v in re.findall(
        r'(?m)^(MemTotal|MemFree|MemAvailable|SwapTotal|SwapFree|Cached|Dirty):\s+(\d+) kB',text)}


def workloads(rows,solver=(),llm=()):
    measured=[]
    for row in rows.splitlines():
        columns=row.split(None,3)
        if len(columns)!=4:continue
        pid,cpu,rss,command=columns
        if not pid.isdigit() or not rss.isdigit() or not re.fullmatch(r'\d+(?:\.\d+)?',cpu):continue
        pid=int(pid)
        name=Path(command.lower()).name
        if pid in solver or re.search(r'/cpu/[a-f0-9]{64}$',command) or 'textile' in name:
            kind='solver'
        elif pid in llm or re.search(r'lm studio|lmstudio|llmster|llama-server|ollama|llm-engine',name):
            kind='llm'
        elif name.startswith(('qemu-system','emulator','qemu-kvm')):kind='emulator'
        else:continue
        measured.append(dict(role=kind,pid=pid,cpuPct=float(cpu),rssKiB=int(rss)))
    return measured


def host(a):
    rows=read('ps','-A','-o','pid=,pcpu=,rss=,comm=')
    values=dict(cores=os.cpu_count(),loadAverage=os.getloadavg(),
                workers=workloads(rows,a.solver_pid,a.llm_pid) if rows is not None else None)
    if platform.system()=='Darwin':
        values['memoryFreePct']=field(r'free percentage:\s*(\d+)%',read('/usr/bin/memory_pressure','-Q'),int)
        values['physicalBytes']=field(r'^(\d+)',read('sysctl','-n','hw.memsize'),int)
    else:
        for typ,path in [('cpu','pressure/cpu'),('memory','pressure/memory'),('memKiB','meminfo')]:
            try:raw=Path('/proc',path).read_text()
            except OSError:continue
            values[typ]=memory(raw) if typ=='memKiB' else pressure(raw)
    return values


# Fixed, read-only guest commands. Do not retrieve log messages or window titles.
GUEST = {
    'sdk':'getprop ro.build.version.sdk',
    'release':'getprop ro.build.version.release',
    'abi':'getprop ro.product.cpu.abi',
    'cores':'getconf _NPROCESSORS_ONLN',
    'mem':'cat /proc/meminfo',
    'cpuPressure':'cat /proc/pressure/cpu',
    'memoryPressure':'cat /proc/pressure/memory',
    'cpu':'dumpsys cpuinfo | grep -E "^[ ]*[0-9.]+% (TOTAL|[0-9]+/)"',
    'ps':'ps -A -o PID,RSS,NAME',
    'windows':r"""dumpsys window displays | grep -Eo '(mCurrentFocus|mFocusedApp|mResumedActivity)=[^}]* u[0-9]+ [a-zA-Z0-9_.]+/|cur=[0-9]+x[0-9]+|mRotation=(ROTATION_)?[0-9]+'""",
    'events':r"""logcat -b events -d -v epoch -s am_anr am_crash | grep -Eo '^[ 0-9.]+[A-Z] (am_anr|am_crash)[ ]*: [[][0-9]+,[0-9]+,[a-zA-Z0-9_.:]+'"""
}


def guest_script(packages):
    commands=dict(GUEST)
    for name in packages:
        if not re.fullmatch(r'[A-Za-z_][A-Za-z_0-9]*(?:\.[A-Za-z_][A-Za-z_0-9]*)+',name):
            raise ValueError('Invalid package')
        commands[name]=f"dumpsys package {name} | grep -Eo 'version(Name|Code)=[0-9A-Za-z._+-]+' | head -2"
    return '\n'.join(f"echo ====:{key}\n{command}" for key,command in commands.items())+'\ntrue'


def guest(raw,packages):
    chunks=re.split(r'(?m)^====:([\w.]+)\r?\n',raw)
    d=dict(zip(chunks[1::2],chunks[2::2]))
    win=d.get('windows','')
    out=dict(sdk=field(r'^(\d+)',d.get('sdk'),int),
             release=field(r'^([0-9.]+)',d.get('release')),abi=field(r'^([a-zA-Z0-9_-]+)',d.get('abi')),
             cores=field(r'^(\d+)',d.get('cores'),int),memKiB=memory(d.get('mem','')),
             cpuPressure=pressure(d.get('cpuPressure','')),memoryPressure=pressure(d.get('memoryPressure','')),
             cpuPct=field(r'^\s*([\d.]+)% TOTAL',d.get('cpu'),float),
             display=field(r'cur=(\d+x\d+)',win),rotation=field(r'mRotation=(?:ROTATION_)?(\d+)',win,int),
             focus=field(r'mCurrentFocus=.*? u\d+ ([\w.]+)/',win),
             focusedApp=field(r'mFocusedApp=.*? u\d+ ([\w.]+)/',win),
             resumed=field(r'mResumedActivity=.*? u\d+ ([\w.]+)/',win),packages={})
    for name in packages:
        proc=re.escape(name)+r'(?::[\w.]+)?'
        rss=re.findall(r'^\s*\d+\s+(\d+)\s+'+proc+r'\s*$',d.get('ps',''),re.M)
        cpu=re.findall(r'^\s*([\d.]+)% \d+/'+proc+r':\s',d.get('cpu',''),re.M)
        events=re.findall(r'([0-9]+\.[0-9]+) .*?(am_anr|am_crash)\s*: \[\d+,\d+,'+proc+r'$',d.get('events',''),re.M)
        out['packages'][name]=dict(version=field(r'versionName=([\w.+-]+)',d.get(name)),
           versionCode=field(r'versionCode=(\d+)',d.get(name),int),
           rssKiB=sum(map(int,rss)) if rss else None,cpuPct=sum(map(float,cpu)) if cpu else None,
           events=[dict(epoch=float(t),event=k) for t,k in events])
    return out


def sample(a):
    cmd=(a.adb,'-s',a.serial,'shell')
    begin=time.monotonic()
    check=read(*cmd,'getprop sys.boot_completed',timeout=4)
    elapsed=1000*(time.monotonic()-begin)
    result=dict(utc=datetime.now(timezone.utc).isoformat(),host=host(a),adbRoundTripMs=round(elapsed,2),
                guestReady=check is not None and check.strip()=='1')
    if result['guestReady']:
        begin=time.monotonic()
        raw=read(*cmd,guest_script(a.package),timeout=20)
        result.update(guest=guest(raw,a.package) if raw else None,guestQueryMs=round(1000*(time.monotonic()-begin),2))
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--adb',default='adb')
    parser.add_argument('--serial',default='emulator-5580')
    parser.add_argument('--samples',type=int,default=3)
    parser.add_argument('--interval',type=float,default=2)
    parser.add_argument('--package',action='append')
    for role in ('solver','llm'):parser.add_argument('--'+role+'-pid',action='append',type=int,default=[])
    a=parser.parse_args()
    if not re.fullmatch(r'emulator-\d+',a.serial) or a.samples<1 or a.interval<0:parser.error('Invalid emulator sampling arguments')
    a.package=a.package or ['com.zhiliaoapp.musically']
    guest_script(a.package)
    adb=shutil.which(a.adb)
    if not adb:parser.error('ADB executable not found')
    sdk=Path(adb).resolve().parent.parent
    try:emulator=field(r'Pkg.Revision\s*=\s*([\d.]+)',(sdk/'emulator/source.properties').read_text())
    except OSError:emulator=None
    report=dict(hostOS=platform.system(),hostVersion=platform.mac_ver()[0] or platform.release(),
                arch=platform.machine(),serial=a.serial,emulatorVersion=emulator,
                adbVersion=field(r'Version ([\w.-]+)',read(adb,'version')),samples=[])
    for n in range(a.samples):
        if n:time.sleep(a.interval)
        report['samples'].append(sample(a))
    print(json.dumps(report,indent=2))
    return 0 if all(s.get('guest') for s in report['samples']) else 1


if __name__=='__main__':raise SystemExit(main())
