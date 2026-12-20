import fcntl
import importlib.util
import json
import os
from pathlib import Path
import plistlib
import pwd
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

_spec = importlib.util.spec_from_file_location(
    "mac_terminal_recovery", Path(__file__).resolve().parents[1] / "deploy" / "mac_terminal_recovery.py")
guard = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(guard)


class TerminalRecoveryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        root = home / 'terminal'
        (root / 'identity').mkdir(parents=True)
        self.calls = []
        self.job = 'state = running\n\tpid = 34520\n'
        self.disabled = ''
        self.loaded = False
        python = str(home / 'miniconda3/bin/python3')
        provider = str(root / 'mac_provider.py')
        for p in (patch.multiple(guard, ROOT=root, HOME=home, STATE=home / 'recovery',
                                  PYTHON=python, PROVIDER=provider, DAEMON=home / 'daemon.plist',
                                  launch=self.launch),
                  patch.object(os, 'chdir'), patch.object(os, 'execv', side_effect=lambda *a: self.calls.append(a)),
                  patch.dict(os.environ)):
            p.start()
            self.addCleanup(p.stop)
        # Use a mocked root owner for the temp daemon plist on unprivileged CI.
        original = Path.stat
        def stat(path, *args, **kwargs):
            result = original(path, *args, **kwargs)
            if path != guard.DAEMON:
                return result
            values = list(result)
            values[4] = 0
            return os.stat_result(values)
        p = patch.object(Path, 'stat', stat)
        p.start()
        self.addCleanup(p.stop)
        guard.DAEMON.write_bytes(plistlib.dumps(dict(Label=guard.LABEL, UserName=pwd.getpwuid(os.getuid()).pw_name,
            ProgramArguments=['/usr/bin/caffeinate', '-is', python, provider, 'worker'])))
        for file in ('worker.lock', 'worker.sqlite', 'terminal_adapter.py', 'mac_provider.py'):
            (root / file).touch()
        adapter = [python, '-S', str(root / 'terminal_adapter.py')]
        self.manifest = dict(site='site1', realm='site', offers=[dict(contract='host.terminal.run:1',
            service='terminal', resource='terminal.mac.node', argv=adapter, acknowledge_argv=adapter + ['--acknowledge'])])
        self.health = dict(state='online', provider='node', resource='terminal.mac.node', last_poll=time.time() - 200)
        self.save('identity/node.json', {'node': 'node'})
        self.save('health.json', self.health)
        self.save('terminal-manifest.json', self.manifest)

    def save(self, name, data):
        (guard.ROOT / name).write_text(json.dumps(data))

    def launch(self, op, *args):
        if op == 'print-disabled':
            return self.disabled
        if op == 'print':
            if args[0].startswith('system/'):
                return self.job
            if args[0].endswith(guard.AGENT) and not self.loaded:
                raise subprocess.CalledProcessError(3, ['launchctl'])
            return ''
        self.assertEqual(op, 'bootstrap')
        self.assertFalse(self.loaded)
        self.loaded = True

    def test_stalled_startup_reuses_provider_and_ledger(self):
        before = {p: p.read_bytes() for p in guard.ROOT.rglob('*') if p.is_file()}
        guard.run()
        self.assertEqual(self.calls, [(guard.PYTHON, [guard.PYTHON, '-BS', guard.PROVIDER, 'worker'])])
        self.assertEqual(before, {p: p.read_bytes() for p in guard.ROOT.rglob('*') if p.is_file()})

    def test_busy_worker_or_recent_poll(self):
        with (guard.ROOT / 'worker.lock').open('r+') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertEqual(guard.observe(), 'worker_active')
            guard.run()
        self.save('health.json', dict(self.health, last_poll=time.time()))
        self.assertEqual(guard.observe(), 'poll_not_stale')
        guard.run()
        self.assertFalse(self.calls)

    def test_stopped_disabled_or_changed_during_recheck(self):
        self.disabled = '"org.biomerte.mac-terminal" => disabled'
        guard.run()
        self.disabled = ''
        self.job = 'state = waiting\npid = 34520'
        guard.run()
        with patch.object(guard, 'observe', side_effect=['eligible', 'worker_active']):
            guard.run()
        self.assertFalse(self.calls)

    def test_no_new_identity_ledger_or_adapter(self):
        self.save('identity/node.json', dict(node='another'))
        guard.run()
        self.save('identity/node.json', dict(node='node'))
        self.manifest['offers'][0]['argv'].remove('-S')
        self.save('terminal-manifest.json', self.manifest)
        guard.run()
        (guard.ROOT / 'worker.sqlite').unlink()
        guard.run()
        self.assertFalse(self.calls)

    def test_idempotent_install_does_not_stop_any_job(self):
        guard.install()
        self.assertTrue(self.loaded)
        guard.install()
        path = guard.HOME / 'Library/LaunchAgents' / (guard.AGENT + '.plist')
        self.assertEqual(plistlib.loads(path.read_bytes())['ProgramArguments'][1], '-BS')
        self.assertFalse(self.calls)

