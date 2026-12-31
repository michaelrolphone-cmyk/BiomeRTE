"""Read-only whole-host diagnostics. Never launch a browser or create a CUDA context.

The guard invokes the same inventory as the actual, unprivileged Room account.
Only the final application can establish a real hardware WebGL context.
"""
import ctypes
import grp
import importlib.util
import json
import os
from pathlib import Path
import pwd
import shutil
import stat
import subprocess
import sys
import tempfile

# X11 is absent from the worker environment. Use ANGLE's headless Vulkan backend.
CHROME_GPU_ARGS = ['--use-gl=angle', '--use-angle=vulkan', '--enable-features=Vulkan',
                   '--disable-vulkan-surface', '--disable-software-rasterizer']
WORKER_PATH = '/usr/local/cuda/bin:/usr/local/bin:/usr/bin:/bin'
GRAPHICS = ('libvulkan.so.1', 'libEGL.so.1', 'libGL.so.1', 'libgbm.so.1', 'libX11.so.6',
            'libnss3.so', 'libatk-1.0.so.0')
COMPUTE = ('libcuda.so.1', 'libnvidia-ml.so.1')


def worker_user():
    if os.geteuid() != 0:
        return {}
    # Prefer the image's dedicated Room identity. Only honor a render group
    # explicitly assigned to it by the administrator. Never inherit root groups.
    try:
        account = pwd.getpwnam('biome-room')
    except KeyError:
        account = pwd.getpwnam('nobody')
    if not account.pw_uid or not account.pw_gid:
        raise RuntimeError('No unprivileged Room account')
    groups = []
    if account.pw_name == 'biome-room':
        try:
            render = grp.getgrnam('render')
            if render.gr_gid and account.pw_name in render.gr_mem:
                groups.append(render.gr_gid)
        except KeyError:
            pass
    return dict(user=account.pw_uid, group=account.pw_gid, extra_groups=groups)


def output(argv):
    try:
        return subprocess.check_output(argv, stderr=subprocess.DEVNULL,
                                       timeout=4, text=True).strip()[:512]
    except (OSError, subprocess.SubprocessError):
        return ''


def sandbox_helpers(chrome):
    """Only inspect an already installed browser helper; never install or chmod it."""
    paths = {Path('/usr/lib/chromium/chrome-sandbox'),
             Path('/usr/lib/chromium-browser/chrome-sandbox'),
             Path('/opt/google/chrome/chrome-sandbox')}
    if chrome:
        paths.add(Path(chrome).resolve().parent / 'chrome-sandbox')
    helpers = {}
    for path in sorted(paths):
        try:
            mode = path.stat()
        except OSError:
            continue
        helpers[str(path)] = dict(root_owned=mode.st_uid == 0,
                                  setuid=bool(mode.st_mode & stat.S_ISUID),
                                  executable=os.access(path, os.X_OK))
    return helpers


def mesa_icd_inventory():
    """A readable Mesa CPU driver manifest is preflight only, not WebGL proof."""
    found = {}
    for base in ('/etc', '/usr/share', '/usr/local/share'):
        for path in Path(base, 'vulkan/icd.d').glob('*lvp*.json'):
            if not os.access(path, os.R_OK):
                continue
            try:
                library = json.loads(path.read_text())['ICD']['library_path']
                if not isinstance(library, str) or not library:
                    raise ValueError('invalid ICD')
                ctypes.CDLL(library)
                found[str(path)] = True
            except (OSError, ValueError, KeyError, TypeError):
                found[str(path)] = False
    return found


def software_blockers(row):
    """CPU Mesa presentation plus CUDA numerics, never an admission override."""
    errors = []
    if not row.get('browser'):
        errors.append('No usable Chromium')
    if row.get('missing_python'):
        errors.append('Missing Room Python modules: ' + ', '.join(row['missing_python']))
    if row.get('missing_graphics'):
        errors.append('Missing browser/graphics libraries: ' + ', '.join(row['missing_graphics']))
    if not any(row.get('mesa_icd', {}).values()):
        errors.append('No loadable Mesa lavapipe software Vulkan ICD')
    helpers = row.get('sandbox_helpers', {})
    if row.get('user_namespace') != 'ok' and not any(
            h.get('root_owned') and h.get('setuid') and h.get('executable') for h in helpers.values()):
        errors.append('No supported Chromium sandbox candidate: user namespace unavailable and no installed root-owned executable setuid helper')
    if row.get('missing_compute'):
        errors.append('Missing CUDA/NVML libraries: ' + ', '.join(row['missing_compute']))
    if not row.get('nvidia_smi'):
        errors.append('CUDA numerical device inventory unavailable as worker')
    return errors


def render_preflight(row):
    """Report independent capabilities. Neither inventory proves actual rendering."""
    return dict(hardware_nvidia=dict(blockers=blockers(row), qualified=False),
                software_mesa_cuda=dict(blockers=software_blockers(row), qualified=False,
                    rendering='CPU Mesa lavapipe (candidate only)', numerics='CUDA (requires separate proof)'))


def worker_inventory():
    if os.geteuid() == 0:
        raise RuntimeError('Cannot inspect graphics as root')
    chrome = shutil.which('chromium') or shutil.which('google-chrome')
    with tempfile.TemporaryDirectory(prefix='room-inventory-') as home:
        os.environ.update(HOME=home, TMPDIR=home, XDG_RUNTIME_DIR=home)
        browser = output([chrome, '--version']) if chrome else ''
        gpu = output(['/usr/bin/nvidia-smi', '--query-gpu=name,driver_version,compute_cap,'
                      'memory.total,memory.free,utilization.gpu', '--format=csv,noheader'])
        nvcc = output(['nvcc', '--version']).splitlines()
        missing = []
        for name in GRAPHICS + COMPUTE:
            try:
                ctypes.CDLL(name)
            except OSError:
                missing.append(name)
        nodes = sorted(Path('/dev/dri').glob('renderD*'))
        icds = [p for base in ('/etc', '/usr/share', '/usr/local/share')
                for p in Path(base, 'vulkan/icd.d').glob('*nvidia*.json')]
        # A failing namespace probe is diagnostic. The actual browser may
        # have another supported sandbox. Never disable it to gain admission.
        try:
            userns = subprocess.run(['unshare', '--user', '/bin/true'], timeout=2,
                                     capture_output=True, text=True)
            namespace = 'ok' if not userns.returncode else userns.stderr.strip()[:160]
        except (OSError, subprocess.SubprocessError):
            namespace = 'probe unavailable'
        return dict(uid=os.geteuid(), python=sys.version.split()[0], chrome=chrome, browser=browser,
                    missing_python=[name for name in ('numpy', 'PIL') if not importlib.util.find_spec(name)],
                    nvidia_smi=gpu, nvcc=nvcc[-2:] if nvcc else [], user_namespace=namespace,
                    nvidia_icd=any(os.access(p, os.R_OK) for p in icds),
                    mesa_icd=mesa_icd_inventory(), sandbox_helpers=sandbox_helpers(chrome),
                    render_nodes={p.name: os.access(p, os.R_OK | os.W_OK) for p in nodes},
                    missing_graphics=[n for n in GRAPHICS if n in missing],
                    missing_compute=[n for n in COMPUTE if n in missing],
                    shm_free_bytes=shutil.disk_usage('/dev/shm').free if Path('/dev/shm').exists() else 0)


def inventory():
    # The controller injects this exact module into the guard over stdin/SSH.
    source = globals().get('_source') or Path(__file__).read_text()
    command = [sys.executable, '-I', '-B', '-c', source, '--worker']
    raw = subprocess.check_output(command, cwd='/', env=dict(PATH=WORKER_PATH, LANG='C.UTF-8'),
                                  stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                  timeout=17, **worker_user())
    row = json.loads(raw)
    row['driver_capabilities'] = os.environ.get('NVIDIA_DRIVER_CAPABILITIES')
    return row


def blockers(row):
    errors = []
    if not row['browser']:
        errors.append('No usable Chromium')
    if row['missing_python']:
        errors.append('Missing Room Python modules: ' + ', '.join(row['missing_python']))
    if row['missing_graphics']:
        errors.append('Missing graphics libraries: ' + ', '.join(row['missing_graphics']))
    if not row['nvidia_icd']:
        errors.append('Missing NVIDIA Vulkan ICD')
    if row['missing_compute']:
        errors.append('Missing CUDA/NVML libraries: ' + ', '.join(row['missing_compute']))
    if not row['nvidia_smi']:
        errors.append('GPU inventory unavailable as worker')
    return errors


def inspect_existing(data):
    import execution_placement as placement
    import rental_cpu
    import vast_compute as vast
    settings = vast.Settings(data)
    rows = []
    for host in rental_cpu.inventory(settings):
        if not placement._eligible(settings, host):
            continue
        try:
            script = Path(__file__).read_bytes()
            raw = vast.run_ssh(vast.ssh_args(host.instance, settings),
                               "python3 -I -B -S -c 'import sys; _source=sys.stdin.read(); exec(_source)' --inventory",
                               data=script, timeout=25)
            rows.append(json.loads(raw))
        except placement.ERRORS as exc:
            rows.append(dict(error=type(exc).__name__))
    return rows


if __name__ == '__main__':
    if sys.argv[1:] == ['--worker']:
        print(json.dumps(worker_inventory()))
    elif sys.argv[1:] == ['--inventory']:
        # When this script comes from stdin it has no source file. Reexec
        # its inventory function in a fresh interpreter after dropping UID.
        row = inventory()
        print(json.dumps(dict(row, blockers=blockers(row), rendering=render_preflight(row))))
    else:
        import argparse
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument('--data', type=Path, default=Path.home()/'.local/share/biome-room/data')
        print(json.dumps(inspect_existing(parser.parse_args().data), indent=2))
