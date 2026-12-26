"""Owned renewable Vast deadline watchdog for retained compute leases.
No vendor modifications or credentials persisted. A stopped container cannot
run a watchdog, so the independent Mac guardian remains authoritative then.
"""
import re,shlex,uuid,math

VERSION=2
ROOT="/workspace/.room-vast-budget"
GEN=re.compile(r"[a-f0-9]{32}\Z")
LABEL=re.compile(r"[A-Za-z0-9-]+\Z")


def directory(row,root=ROOT):
    if not LABEL.fullmatch(row["label"]):raise ValueError("Invalid watchdog identity")
    return root+"/"+row["label"]


def initial_fields(row,quote,now):
    provider=now+float(quote["duration"])
    if quote.get("end_date") is not None:provider=min(provider,float(quote["end_date"]))
    ceiling=min(provider,float(row.get("sessionDeadline",provider)))
    deadline=min(float(row["deadline"]),ceiling)
    return dict(watchdogVersion=VERSION,providerDeadline=provider,watchdogCeiling=int(ceiling),
                financialDeadline=float(row.get("financialDeadline",deadline)),deadline=deadline,watchdogDeadline=int(deadline),watchdogGeneration=uuid.uuid4().hex)


def financial_forecast(credit,rate,network,now,floor,reserve_seconds):
    if rate<=0:return float("inf")
    return now+math.floor((float(credit)-floor-float(network))*3600/float(rate)-reserve_seconds)

def limit(row,credit,rate,network,now,floor,reserve_seconds):
    # Actual provider ceiling and explicit owner duration are immutable; only
    # the financial forecast is recalculated. No monthly cap.
    ceiling=min(float(row["providerDeadline"]),float(row.get("sessionDeadline",row["providerDeadline"])))
    return min(ceiling,financial_forecast(credit,rate,network,now,floor,reserve_seconds))


def onstart(row,root=ROOT,*,authenticated=False):
    d=shlex.quote(directory(row,root));g=row["watchdogGeneration"];deadline=int(row["watchdogDeadline"]);ceiling=int(row["watchdogCeiling"])
    if not GEN.fullmatch(g) or deadline>ceiling:raise ValueError("Invalid watchdog initial receipt")
    # Existing state is NEVER overwritten on provider restart. The immutable
    # startup recipe supplies the initial financial fallback only if absent.
    inner=r"""set -eu
d="""+d+r"""
mkdir -p "$d"
exec 8>"$d/runner.lock"
flock -n 8 || exit 0
exec 9>"$d/state.lock"
flock 9
if [ ! -s "$d/state" ]; then printf '%s %s\n' """+g+" "+str(deadline)+r""" >"$d/state.tmp"; mv "$d/state.tmp" "$d/state"; fi
ticks=$(awk '{print $22}' /proc/$$/stat)
printf '%s %s %s %s\n' "$$" "$ticks" "$CONTAINER_ID" """+str(ceiling)+r""" >"$d/ready.tmp"
mv "$d/ready.tmp" "$d/ready"
flock -u 9
while :; do
 flock 9
 generation=invalid; cutoff=0
 read -r generation cutoff <"$d/state" || cutoff=0
 case "$cutoff" in ''|*[!0-9]*) cutoff=0;; esac
 now=$(date +%s)
 if [ -f "$d/terminal" ] || [ "$cutoff" -gt """+str(ceiling)+r""" ] || [ "$now" -ge "$cutoff" ]; then
  printf '%s %s\n' "$generation" "$cutoff" >"$d/terminal.tmp"; mv "$d/terminal.tmp" "$d/terminal"
  flock -u 9
  while :; do curl -fsS --max-time 15 -X DELETE -H "Authorization: Bearer $CONTAINER_API_KEY" "https://console.vast.ai/api/v0/instances/$CONTAINER_ID/" >/dev/null 2>&1 && exit 0; sleep 5; done
 fi
 flock -u 9
 sleep 2
done"""
    launch="{ nohup bash -c "+shlex.quote(inner)+" >/dev/null 2>&1 </dev/null & }"
    if authenticated:
        # The scoped key is kept entirely in the rented container, never
        # copied to the Mac and never logged.
        launch='CONTAINER_ID='+shlex.quote(str(row["id"]))+'; if [ -z "$CONTAINER_API_KEY" ]; then CONTAINER_API_KEY=$(tr "\\000" "\\n" </proc/1/environ | sed -n "s/^CONTAINER_API_KEY=//p" | head -n1); fi; export CONTAINER_ID CONTAINER_API_KEY; test -n "$CONTAINER_API_KEY" && '+launch
    if len(launch.encode())>4048:raise ValueError("Owned onstart exceeds provider supported size")
    return launch


def status_command(row,root=ROOT):
    d=shlex.quote(directory(row,root))
    return r"""set -eu
d="""+d+r"""
if [ -f "$d/terminal" ]; then printf terminal; exit 0; fi
if [ ! -s "$d/state" ] || [ ! -s "$d/ready" ]; then printf waiting; exit 0; fi
read -r pid ticks contract ceiling <"$d/ready"
if ! kill -0 "$pid" 2>/dev/null || [ "$(awk '{print $22}' /proc/"$pid"/stat 2>/dev/null)" != "$ticks" ]; then printf waiting; exit 0; fi
read -r generation cutoff <"$d/state"
printf 'ready %s %s %s %s\n' "$contract" "$generation" "$cutoff" "$ceiling" """


def parse_status(raw,row):
    text=raw.decode().strip() if isinstance(raw,bytes) else raw.strip()
    if text in ("waiting","terminal"):return text
    a=text.split()
    if len(a)!=5 or a[0]!="ready" or a[1]!=str(row["id"]) or not GEN.fullmatch(a[2]):raise ValueError("Unverified watchdog contract/receipt")
    d,c=int(a[3]),int(a[4])
    if c!=row["watchdogCeiling"] or d>c:raise ValueError("Remote watchdog ceiling mismatch")
    return dict(generation=a[2],deadline=d)


def update_command(row,desired,root=ROOT):
    old=row["watchdogGeneration"];old_d=int(row["watchdogDeadline"]);new=desired["generation"];new_d=int(desired["deadline"]);ceiling=int(row["watchdogCeiling"])
    if not GEN.fullmatch(old) or not GEN.fullmatch(new) or new_d>ceiling:raise ValueError("Invalid financial renewal")
    d=shlex.quote(directory(row,root))
    return r"""set -eu
d="""+d+r"""
exec 9>"$d/state.lock"
flock 9
test ! -e "$d/terminal"
read -r generation cutoff <"$d/state"
now=$(date +%s)
test "$now" -lt "$cutoff"
test "$now" -lt """+str(new_d)+r"""
if [ "$generation $cutoff" != """+shlex.quote(new+" "+str(new_d))+r""" ]; then
 test "$generation $cutoff" = """+shlex.quote(old+" "+str(old_d))+r"""
 printf '%s %s\n' """+new+" "+str(new_d)+r""" >"$d/state.tmp"
 mv "$d/state.tmp" "$d/state"
fi
printf 'updated %s %s\n' """+new+" "+str(new_d)+r"""
"""


def desired(row,deadline):
    deadline=min(int(deadline),int(row["watchdogCeiling"]))
    return dict(generation=uuid.uuid4().hex,deadline=deadline)
