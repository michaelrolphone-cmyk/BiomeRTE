"""Actual Linux watchdog/lock/restart qualification.
Uses an already-cached Ubuntu image and no network; only a mock DELETE logs.
Run: python3 tests/qualify_vast_watchdog_linux.py [docker-path]
"""
import subprocess,sys,time,shlex
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import vast_watchdog as w

def main():
    now=int(time.time())
    row=dict(id=42,label="fixture",watchdogCeiling=now+90,watchdogDeadline=now+12,watchdogGeneration="a"*32)
    root="/tmp/neutral-budget";desired=dict(generation="b"*32,deadline=now+25)
    launch=w.onstart(row,root);status=w.status_command(row,root);update=w.update_command(row,desired,root)
    second=w.update_command(row,dict(generation="c"*32,deadline=now+30),root)
    final=dict(row,watchdogGeneration="b"*32,watchdogDeadline=now+25)
    newstat=w.status_command(final,root)
    script="""set -eu
mkdir -p /tmp/bin
printf '#!/bin/sh\\nprintf deleted >>/tmp/deletes\\nexit 0\\n' >/tmp/bin/curl
chmod +x /tmp/bin/curl
export PATH=/tmp/bin:$PATH CONTAINER_ID=42 CONTAINER_API_KEY=neutral
"""+launch+"\n"+"""for n in $(seq 1 20); do s=$(bash -c """+shlex.quote(status)+"""); case "$s" in ready*) break;; esac; sleep .2; done
test "$s" = 'ready 42 """+"a"*32+" "+str(row["watchdogDeadline"])+" "+str(row["watchdogCeiling"])+"""'
echo initial-ready
bash -c """+shlex.quote(update)+"""
if bash -c """+shlex.quote(second)+"""; then echo duplicate-revision-applied; exit 1; fi
echo stale-revision-rejected
p=$(awk '{print $1}' /tmp/neutral-budget/fixture/ready)
kill "$p"
sleep 3
"""+launch+"\n"+"""for n in $(seq 1 20); do s=$(bash -c """+shlex.quote(newstat)+"""); case "$s" in ready*) break;; esac; sleep .2; done
test "$s" = 'ready 42 """+"b"*32+" "+str(desired["deadline"])+" "+str(row["watchdogCeiling"])+"""'
echo restarted-same-state
while [ "$(date +%s)" -le """+str(row["watchdogDeadline"])+""" ]; do sleep 1; done
test ! -e /tmp/deletes
echo original-cutoff-passed-without-delete
while [ "$(date +%s)" -le """+str(desired["deadline"]+3)+""" ] && [ ! -e /tmp/deletes ]; do sleep 1; done
test -e /tmp/deletes
test -f /tmp/neutral-budget/fixture/terminal
echo renewed-cutoff-deleted-only-mock
if bash -c """+shlex.quote(update)+"""; then echo terminal-renewed; exit 1; fi
echo terminal-renew-rejected
"""
    docker=sys.argv[1] if len(sys.argv)>1 else "docker"
    subprocess.run([docker,"run","--rm","--pull","never","--network","none","--memory","64m","--cpus","0.25","-i","ubuntu:22.04","bash","-s"],
                   input=script,text=True,check=True,timeout=100)
if __name__=="__main__":main()
