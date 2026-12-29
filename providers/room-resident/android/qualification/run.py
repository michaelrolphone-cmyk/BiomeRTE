#!/usr/bin/env python3
"""Exercise a disposable Android 35 AVD. Never attach to an existing handset.

From providers/room-resident/android with a JDK, Pillow and the installed SDK
(platform android-35, build-tools 35.0.0, cmdline-tools/latest, emulator,
platform-tools and a Google Play image matching this machine's architecture):

    python3 qualification/run.py --sdk "$HOME/.local/share/biome-room/play-phone/sdk"

Use --source /path/to/baseline/android for comparison. Repeat with --contend
to add one temporary CPU worker. Metrics cover the capture and native input
boundary. No Room API, owner browser, model, network app or social account.
"""
import argparse
from collections import Counter
from contextlib import contextmanager
import io
import json
import math
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import zipfile

from PIL import Image

HERE = Path(__file__).resolve().parent
APP = 'org.biomerte.probe'


def run(*args, **kw):
    subprocess.run(args, check=True, timeout=120, stdout=sys.stderr, **kw)


def build(a):
    tools = a.sdk/'build-tools/35.0.0'
    android = a.sdk/'platforms/android-35/android.jar'
    temp = a.root
    apk = temp/'unsigned.apk'
    run(tools/'aapt2', 'link', '-I', android, '--manifest', HERE/'AndroidManifest.xml', '-o', apk)
    run('javac', '--release', '11', '-classpath', android, '-d', temp, HERE/'Probe.java')
    run(tools/'d8', '--lib', android, '--min-api', '33', '--output', temp,
        temp/'org/biomerte/probe/Probe.class')
    with zipfile.ZipFile(apk, 'a') as out:
        out.write(temp/'classes.dex', 'classes.dex')
    signed = temp/'probe.apk'
    key = temp/'test-only.jks'
    run(tools/'zipalign', '4', apk, signed)
    run('keytool', '-genkeypair', '-keystore', key, '-storepass', 'temporary', '-keypass', 'temporary',
        '-keyalg', 'RSA', '-alias', 'probe', '-dname', 'CN=Disposable test')
    run(tools/'apksigner', 'sign', '--ks', key, '--ks-pass', 'pass:temporary', signed)
    return signed


def check_empty(a, phone):
    # Fail closed on unknown account output or an image with existing Room data.
    if not re.fullmatch('RoomProbe[0-9a-f]{16}', a.name) or phone.serial != 'emulator-5584':
        raise RuntimeError('Not a disposable probe')
    play_avd.selected(phone, a)
    counts = re.findall(rb'(?m)^\s*Accounts:\s*(\d+)\s*$', phone.adb('shell', 'dumpsys', 'account'))
    if not counts or any(int(n) for n in counts):
        raise RuntimeError('Cannot establish an account-free guest')
    installed = phone.adb('shell', 'pm', 'list', 'packages').splitlines()
    if not installed or any(b'package:'+p.encode() in installed for p in (handset.APP, APP, *handset.TIKTOK)):
        raise RuntimeError('Refusing non-empty Android profile')


@contextmanager
def disposable(a):
    # The emulator process, AVD files and signing key belong only to this run.
    # Do not kill a listener, reuse the resident console or use adb emu kill.
    a.name = 'RoomProbe'+uuid.uuid4().hex[:16]
    a.avds = a.root/'avd'
    a.avds.mkdir()
    a.console_port, a.port, a.action = 5584, 0, 'verify'
    a.serial = 'emulator-5584'
    play_avd.configure(a)
    apk = build(a)
    abi = 'arm64-v8a' if platform.machine().lower() in ('arm64','aarch64') else 'x86_64'
    run(a.sdk/'cmdline-tools/latest/bin/avdmanager', 'create', 'avd', '-n', a.name, '-k',
        'system-images;android-35;google_apis_playstore;'+abi, '-d', 'pixel_6',
        '-p', a.avds/(a.name+'.avd'), input=b'no\n')
    play_avd.ensure_ports(a)
    with (a.root/'emulator.log').open('wb') as log:
        proc = subprocess.Popen(play_avd.command(a), stdout=log, stderr=log)
        phone = bridge.Handset('', 'play', a.serial)
        try:
            play_avd.booted(phone, a, proc, threading.Event())
            check_empty(a, phone)
            for channel in ('wifi', 'data'):
                phone.adb('shell', 'svc', channel, 'disable')
            if b'Success' not in phone.adb('install', str(apk), timeout=60):
                raise RuntimeError('Test activity was not installed')
            phone.adb('shell', 'settings', 'put', 'secure', 'show_ime_with_hard_keyboard', '1')
            phone.adb('shell', 'wm', 'dismiss-keyguard')
            yield phone
        finally:
            phone.worker.shutdown(wait=False)
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


def percentile(samples):
    return {key: round(sorted(samples)[math.ceil(len(samples)*q)-1], 2) if samples else None
            for key, q in [('p50', .5), ('p95', .95), ('max', 1)]}


def controls(state):
    return {n['label'].casefold(): n for n in state['nodes']}


def qualify(a, phone, result):
    jar = live_capture.build(a.sdk, a.root/'capture')
    frames = result['frames'] = Counter()
    times = result['observations'] = []
    ages, decodes = [], []
    actions = result['actions'] = []
    superseded = 0
    def shell(*args):
        play_avd.selected(phone,a)
        return phone.adb('shell', *args, timeout=20)

    def capture(name, started, match, timeout=12):
        nonlocal superseded
        deadline = time.monotonic()+timeout
        while time.monotonic()<deadline:
            try:
                frame = phone.capture_stream.take(started)
            except EOFError:
                frames['interrupted'] += 1
                phone.capture_stream.close()
                play_avd.selected(phone,a)
                phone.capture_stream = live_capture.Capture(phone, jar)
                continue
            state = handset.observation(phone.adb, frame[0], None, capture=frame)
            if not frame[4] or state.get('sensitive') or state.get('blocked'):
                frames[state.get('captureState') or state.get('blocked') or 'missing'] += 1
                continue
            begin = time.monotonic()
            with Image.open(io.BytesIO(frame[4])) as image:
                image.load()
                if image.size != (state['width'],state['height']):
                    raise RuntimeError('Pixel / control size mismatch')
            decodes.append((time.monotonic()-begin)*1000)
            frames['valid'] += 1
            timing = state.get('captureTiming')
            if timing:
                ages.append((time.time()-timing['capturedAt'])*1000)
                superseded = max(superseded, timing['superseded'])
            if match(state):
                times.append(dict(test=name, ms=round((time.monotonic()-started)*1000,2),
                                  size=list(frame[1:3]), controls=len(state['nodes']),
                                  focus=state.get('focusWindow')))
                return state
        times.append(dict(test=name, ms=None))
        return None

    def launch(name):
        play_avd.selected(phone,a)
        start = time.monotonic()
        shell('am','start','-n',APP+'/.Probe')
        return capture(name,start,lambda s:s['package']==APP and 'stall' in controls(s))

    def press(state, label, effect, timeout=12):
        record = dict(target=label, accepted=False, effect=False)
        actions.append(record)
        if state is None or label not in controls(state): return None
        node = controls(state)[label]
        point = dict(x=node['x'],y=node['y'])
        cmd = dict(action='phone',target='tap',view=state['view'],input=point)
        record['pixel'] = list(map(int,handset.position(point,'',state)))
        try:
            play_avd.selected(phone,a)
            handset.verify_window(phone.adb,state,state['nativeComponent'],command=cmd)
            start = time.monotonic()
            handset.perform(phone.adb,cmd,state)
            record['accepted'] = True
        except (handset.Declined,KeyError):
            return None
        if not effect:return start
        after = capture(label,start,effect,timeout)
        record['effect'] = bool(after)
        return after

    def anrs():
        return shell('logcat','-b','events','-d','-s','am_anr').count(APP.encode())

    start = time.monotonic()
    phone.capture_stream = live_capture.Capture(phone, jar)
    try:
        capture('first',start,lambda s:True)
        initial = anrs()
        for i in range(3):
            shell('am','force-stop',APP)
            state = launch('launch-'+str(i))
            press(state,'count',lambda s:'counted 1' in controls(s))
        start = time.monotonic()
        shell('am','start','-a','android.settings.SETTINGS')
        state = capture('settings',start,lambda s:s['package']=='com.android.settings')
        for key in ('HOME','APP_SWITCH','HOME'):
            start = time.monotonic()
            previous = state and state['view']
            shell('input','keyevent',key)
            state = capture(key,start,lambda s:s['package']!=APP and s['view']!=previous,3)
        start = time.monotonic()
        shell('cmd','statusbar','expand-notifications')
        capture('notification-shade',start,lambda s:s['package']=='com.android.systemui')
        shell('cmd','statusbar','collapse')
        state = launch('switch-back')
        press(state,'entry',lambda s:any(n['editable'] and n['focused'] for n in s['nodes']))
        result['imeShown'] = bool(re.search(rb'(?:mInputShown|isInputViewShown)=true',
                                             shell('dumpsys','input_method')))
        shell('input','keyevent','BACK')
        for rotation in ('1','0'):
            start = time.monotonic()
            shell('wm','user-rotation','lock',rotation)
            capture('rotate-'+rotation,start,lambda s:s['package']==APP and
                    (s['width']>s['height'])==(rotation=='1') and
                    s.get('focusWindow',{}).get('rotation',int(rotation))==int(rotation))
        start = time.monotonic()
        shell('wm','size','720x1280')
        state = capture('resize',start,lambda s:(s['width'],s['height'])==(720,1280) and s['package']==APP)
        press(state,'permission',lambda s:'permissioncontroller' in s['package'] and
              sum(n.get('clickable',False) for n in s['nodes'])>=2)
        # Terminate only the disposable requesting fixture. Never answer a dialog.
        shell('am','force-stop',APP)
        launch('post-permission')
        start = time.monotonic()
        phone.capture_stream.close()
        play_avd.selected(phone,a)
        phone.capture_stream = live_capture.Capture(phone, jar)
        state = capture('capture-restart',start,lambda s:s['package']==APP and 'stall' in controls(s))
        result['ordinaryAnrs'] = anrs()-initial
        start = press(state,'stall',None)
        if start is not None:
            while time.monotonic()-start<4:
                if b'Test stall entered' in shell('logcat','-d','-s','RoomProbe'):
                    actions[-1]['effect']=True
                    break
                time.sleep(.1)
            if actions[-1]['effect'] and handset.focus(phone.adb).partition('/')[0]==APP:
                # A second queued input makes Android measure input unresponsiveness.
                # Do not block the observation loop on that input completing.
                pending = phone.worker.submit(shell,'input','keyevent','DPAD_DOWN')
                capture('anr-dialog',start,lambda s:s.get('focusWindow',{}).get('windowType')==3
                        and {'wait','close app'}<=controls(s).keys(),20)
                try:
                    pending.result(timeout=22)
                    result['pendingInput']='returned'
                except (RuntimeError,subprocess.TimeoutExpired,TimeoutError):
                    result['pendingInput']='unconfirmed'
        result['fixtureAnrs'] = anrs()-initial-result['ordinaryAnrs']
    finally:
        phone.capture_stream.close()
        result.update(measuredAgeMs=percentile(ages),decodeMs=percentile(decodes),
                      availability=frames['valid']/max(1,sum(frames.values())),
                      maxSupersededPerStream=superseded if ages else None)


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sdk',type=Path,required=True)
    parser.add_argument('--source',type=Path,default=HERE.parent)
    parser.add_argument('--contend',action='store_true')
    args=parser.parse_args()
    args.sdk=args.sdk.expanduser().resolve()
    sys.path.insert(0,str(args.source.resolve()))
    import bridge, handset, live_capture, play_avd
    report=dict(source=str(args.source.resolve()),contend=args.contend)
    with tempfile.TemporaryDirectory(prefix='room-probe-') as directory:
        args.root=Path(directory)
        with disposable(args) as probe:
            load=None
            try:
                if args.contend:
                    load=subprocess.Popen([sys.executable,'-c',
                        'import time\nend=time.monotonic()+180\nwhile time.monotonic()<end: pass'])
                qualify(args,probe,report)
            finally:
                if load is not None:
                    load.terminate()
                    load.wait()
                print(json.dumps(report,indent=2))
    if (not report.get('fixtureAnrs') or report['ordinaryAnrs'] or not report['imeShown']
            or any(not x['effect'] for x in report['actions'])
            or any(x['ms'] is None for x in report['observations'])
            or not any(x['test']=='anr-dialog' for x in report['observations'])):
        sys.exit('Incomplete Android qualification')
