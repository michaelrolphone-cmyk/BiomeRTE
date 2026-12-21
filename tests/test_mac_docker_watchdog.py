import datetime
import importlib.util
import json
import os
from pathlib import Path
import plistlib
import subprocess
import tempfile
import unittest
from unittest.mock import patch

# The controller authority installer also exports a top-level "deploy" module.
_spec = importlib.util.spec_from_file_location(
    "mac_docker_watchdog", Path(__file__).resolve().parents[1] / "deploy" / "mac_docker_watchdog.py")
wd = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(wd)


class DockerWatchdogTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        home = Path(directory.name)
        for obj, name, value in (
                (wd, 'HOME', home), (wd, 'PROVIDER', home / 'provider.json'),
                (wd, 'STATE', home / 'watchdog'), (wd, 'RECOVERY', home / 'recovery'),
                (wd, 'SOCKET', home / '.docker/run/docker.sock'),
                (wd.sys, 'platform', 'darwin'), (wd.os, 'getuid', lambda: 501),
                (wd.time, 'time', lambda: self.now), (wd.time, 'sleep', lambda _: None),
                (wd.subprocess, 'run', self.command)):
            p = patch.object(obj, name, value)
            p.start()
            self.addCleanup(p.stop)
        env = patch.dict(os.environ, {}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.now = 1800000000
        self.desktop = {'Status': 'running', 'PauseType': '', 'SessionID': 'boot-1'}
        self.context = wd.CONTEXT
        self.socket = 'unix://' + str(wd.SOCKET)
        self.ping = b'OK\n200'
        self.version = b'{"Version":"29.9.3"}\n200'
        self.cid = 'c' * 64
        self.worker = 'a' * 64
        self.child = 'e' * 64
        self.local_ids = self.child
        self.health = None
        self.runner = [self.cid, '/' + wd.NAME, {wd.OWNER: self.worker}, 'unless-stopped',
                       {'Status': 'running', 'Running': True}]
        self.events = 'die\n'
        self.actions = []
        self.provider = dict(socket=str(wd.SOCKET), desktop=True, executable=wd.DOCKER)
        wd.write_json(wd.PROVIDER, self.provider)
        wd.write_json(wd.STATE / 'config.json', {'worker_id': self.worker, 'enabled': True})
        wd.write_json(home / '.local/share/biomerte-docker-services/config/runner.json',
                      {'worker_id': self.worker})
        self.loaded = False
        self.fail_bootstrap = False
        self.timeout_restart = False
        self.timeout_status = False
        self.boot_time = self.now - 300
        self.process_absent = False
        self.fail_open = False

    def command(self, args, **kwargs):
        self.assertIn('timeout', kwargs)
        if args[0] == '/usr/sbin/sysctl':
            return subprocess.CompletedProcess(args, 0, f'{{ sec = {self.boot_time}, usec = 123 }}'.encode())
        if args[0] == '/usr/bin/pgrep':
            return subprocess.CompletedProcess(args, 1 if self.process_absent else 0, b'')
        if args[0] == '/usr/bin/open':
            self.assertEqual(args[1:], ['-a', wd.DESKTOP_APP])
            self.assertEqual(wd.read(wd.STATE / 'status.json')['boot_start']['state'], 'attempted')
            self.actions.append(args)
            if self.fail_open:
                raise subprocess.TimeoutExpired(args, kwargs['timeout'])
            return subprocess.CompletedProcess(args, 0, b'')
        if args[0] == '/bin/launchctl':
            rc = 0
            if args[1] == 'print' and args[2].endswith(wd.LABEL):
                rc = 0 if self.loaded else 1
            if args[1] == 'bootout':
                self.loaded = False
            if args[1] == 'bootstrap':
                if self.fail_bootstrap:
                    self.fail_bootstrap = False
                    rc = 8
                else:
                    self.loaded = True
            return subprocess.CompletedProcess(args, rc)
        if args[0] == '/usr/bin/curl':
            self.assertIn(str(wd.SOCKET), args)
            self.assertIn(args[-1], ['http://localhost/_ping', 'http://localhost/version'])
            data = self.ping if args[-1].endswith('_ping') else self.version
            if isinstance(data, int):
                return subprocess.CompletedProcess(args, data)
            return subprocess.CompletedProcess(args, 0, data)
        self.assertEqual(args[0], wd.DOCKER)
        if args[1:] == ['context', 'show']:
            out = self.context
        elif args[1:] == ['context', 'inspect', wd.CONTEXT]:
            out = json.dumps([dict(Name=self.context, Endpoints={'docker': {'Host': self.socket}})])
        elif args[1:] == ['desktop', 'status', '--format', 'json']:
            if self.timeout_status:
                raise subprocess.TimeoutExpired(args, kwargs['timeout'])
            if self.desktop is None:
                raise subprocess.CalledProcessError(1, args, stderr=b'Could not retrieve status. Is Docker Desktop running?')
            out = json.dumps(self.desktop)
        elif args[1:5] == ['--context', wd.CONTEXT, 'container', 'ls']:
            self.assertIn('label=org.biomerte.service.managed=true', args)
            self.assertIn('label=org.biomerte.service.worker=' + self.worker, args)
            self.assertIn('label=org.biomerte.service.id=site-controller-runtime', args)
            out = self.local_ids
        elif args[1:5] == ['--context', wd.CONTEXT, 'container', 'inspect']:
            if args[-1] == self.child:
                stamp = datetime.datetime.fromtimestamp(self.now - 5, datetime.timezone.utc)
                out = self.health if self.health is not None else 'running healthy ' + stamp.isoformat()
            else:
                self.assertEqual(args[-1], wd.NAME)
                out = json.dumps(self.runner)
        elif args[1:4] == ['--context', wd.CONTEXT, 'events']:
            self.assertIn('container=' + self.cid, args)
            out = self.events
        else:
            self.assertEqual(wd.read(wd.STATE / 'status.json')['last_action']['outcome'], 'requested')
            self.actions.append(args[1:])
            if self.timeout_restart and args[1:3] == ['desktop', 'restart']:
                self.assertGreater(kwargs['timeout'], 240)
                self.assertEqual(wd.read(wd.STATE / 'status.json')['pending_restart']['session'], 'boot-1')
                self.now += kwargs['timeout']
                raise subprocess.TimeoutExpired(args, kwargs['timeout'])
            out = ''
        return subprocess.CompletedProcess(args, 0, out.encode())

    def advance(self, count):
        for _ in range(count):
            state = wd.tick()
            self.now += wd.INTERVAL
        return state

    def test_running_desktop_with_two_http_500s_then_slow_stop(self):
        self.ping = self.version = b'Internal Server Error\n500'
        self.advance(4)
        self.assertFalse(self.actions)
        result = self.advance(1)
        self.assertEqual(self.actions, [['desktop', 'restart', '--detach', '--timeout', '240']])
        self.assertNotIn('last_healthy', result)
        self.assertEqual(result['observation']['ping'], '500')
        self.desktop['Status'] = 'stopping'
        self.advance(4)
        self.desktop, self.ping, self.version = None, 7, 7
        self.advance(6)
        self.assertEqual(len(self.actions), 2)
        self.assertEqual(self.actions[1], ['desktop', 'start', '--detach', '--timeout', '50'])
        self.desktop = {'Status': 'running', 'SessionID': 'boot-2'}
        self.ping, self.version = b'OK\n200', b'{"Version":"29.9.3"}\n200'
        self.assertEqual(self.advance(1)['observation']['state'], 'healthy')

    def test_running_supervisor_does_not_prove_controller_readiness(self):
        self.advance(1)
        baseline = self.now - wd.INTERVAL
        for self.local_ids, self.health, expected in (
                ('', '', 'not_local'), (self.child + '\n' + 'b' * 64, '', 'ambiguous'),
                (self.child, 'running starting', 'starting'),
                (self.child, 'running unhealthy', 'unhealthy'),
                (self.child, 'paused healthy', 'unverified'),
                (self.child, 'running healthy', 'unverified'),
                (self.child, 'running healthy 2020-04-01T03:04:05.123456789Z', 'stale')):
            state = self.advance(6)
            self.assertEqual(state['observation']['state'], 'runner_running')
            self.assertEqual(state['observation']['local_controller'], expected)
            self.assertEqual(state['last_healthy'], baseline)
            self.assertGreater(state['last_runner_ok'], baseline)
        with patch.object(wd, 'local_controller', side_effect=subprocess.TimeoutExpired('probe', 8)):
            self.assertEqual(self.advance(5)['observation']['local_controller'], 'unverified')
        self.health = None
        state = self.advance(1)
        self.assertEqual(state['observation']['local_controller'], 'ready')
        self.assertEqual(state['last_healthy'], self.now - wd.INTERVAL)
        self.assertFalse(self.actions)

    def test_recheck_recovery_vetoes_restart(self):
        self.ping = self.version = 28
        self.advance(4)
        with patch.object(wd, 'probe', side_effect=['timeout', '500', 'ok', 'ok']):
            self.assertEqual(self.advance(1)['observation']['state'], 'healthy')
        self.assertFalse(self.actions)

    def test_timeout_obscured_stopping_transition_and_left_engine_stopped(self):
        self.ping = self.version = b'Engine failed\n500'
        self.timeout_restart = True
        state = self.advance(5)
        self.assertEqual(state['last_action']['outcome'], 'TimeoutExpired')
        self.desktop, self.ping, self.version = None, 7, 7
        self.advance(7)
        self.assertEqual([a[:2] for a in self.actions], [['desktop', 'restart'], ['desktop', 'start']])

    def test_unrelated_stops_never_trigger_a_start(self):
        self.desktop, self.ping, self.version = None, 7, 7
        self.advance(9)
        self.assertFalse(self.actions)

    def test_sleep_session_change_and_cooldown(self):
        self.ping = self.version = 28
        self.advance(4)
        self.now += 400
        self.advance(3)
        self.desktop['SessionID'] = 'boot-2'
        self.advance(4)
        self.assertFalse(self.actions)
        self.advance(1)
        self.advance(14)
        self.assertEqual(len(self.actions), 1)
        self.desktop['SessionID'] = 'boot-3'
        self.desktop['Status'] = 'stopping'
        self.advance(1)
        self.desktop, self.ping, self.version = None, 7, 7
        self.advance(10)
        self.assertEqual(len(self.actions), 1)

    def test_abstains_when_paused_unknown_custom_partial_or_disabled(self):
        self.advance(8)
        self.version = 28
        self.advance(6)
        self.ping, self.version = b'paused\n500', 7
        self.advance(6)
        self.ping, self.version = b'Forbidden\n403', b'Cannot comply\n500'
        self.advance(6)
        self.ping = self.version = 7
        self.desktop['PauseType'] = 'user'
        self.advance(6)
        self.desktop['PauseType'] = ''
        for status in ('starting', 'stopping', 'stopped'):
            self.desktop['Status'] = status
            self.advance(6)
        self.desktop['Status'] = 'running'
        self.context = 'custom'
        self.advance(6)
        self.context = wd.CONTEXT
        self.socket = 'tcp://remote'
        self.advance(6)
        self.socket = 'unix://' + str(wd.SOCKET)
        self.provider['desktop'] = False
        wd.write_json(wd.PROVIDER, self.provider)
        self.advance(6)
        self.provider['desktop'] = True
        wd.write_json(wd.PROVIDER, self.provider)
        with patch.dict(os.environ, {'DOCKER_HOST': 'tcp://remote'}):
            self.advance(6)
        (wd.STATE / 'paused').touch()
        self.advance(6)
        (wd.STATE / 'paused').unlink()
        wd.write_json(wd.STATE / 'config.json', {'enabled': False})
        self.advance(6)
        self.assertFalse(self.actions)

    def test_only_exact_supervisor_with_confirmed_crash(self):
        self.runner[-1] = {'Status': 'exited', 'ExitCode': 1, 'FinishedAt': '2026-12-19T21:00:00.000Z'}
        for index, value in ((1, '/biomerte-service-runner-old'), (1, '/managed-child'),
                             (2, {wd.OWNER: 'wrong'}), (3, 'no')):
            old, self.runner[index] = self.runner[index], value
            self.advance(6)
            self.runner[index] = old
        for self.events in ('', 'die\nstop\n', 'kill\ndie\n'):
            self.advance(6)
        self.events = 'die\n'
        for self.runner[-1]['ExitCode'] in (0, 137, 143):
            self.advance(6)
        self.assertFalse(self.actions)
        self.runner[-1]['ExitCode'] = 1
        self.advance(5)
        self.assertEqual(self.actions, [['--context', wd.CONTEXT, 'container', 'start', self.cid]])

    def enable_boot_start(self):
        cfg = wd.read(wd.STATE / 'config.json')
        cfg['start_after_boot'] = True
        wd.write_json(wd.STATE / 'config.json', cfg)
        self.assertEqual(self.advance(1)['boot_start']['state'], 'baseline')

    def reboot_stopped(self):
        self.now += 180
        self.boot_time = self.now - 30
        self.desktop, self.ping, self.version = None, 7, 7
        self.process_absent = True
        self.timeout_status = True

    def test_boot_start_once_after_real_reboot_even_when_status_hangs(self):
        self.enable_boot_start()
        self.reboot_stopped()
        self.assertEqual(self.advance(1)['boot_start']['state'], 'pending')
        self.assertFalse(self.actions)
        state = self.advance(1)
        self.assertEqual(state['boot_start']['state'], 'attempted')
        self.assertEqual(len(self.actions), 1)
        self.assertNotEqual(state.get('last_healthy'), state['observed_at'])
        self.advance(8)
        self.assertEqual(len(self.actions), 1)

    def test_boot_start_does_not_override_same_boot_manual_stop(self):
        self.enable_boot_start()
        self.desktop, self.ping, self.version = None, 7, 7
        self.process_absent = True
        self.timeout_status = True
        self.advance(8)
        self.assertFalse(self.actions)

    def test_boot_start_closed_by_pause_presence_or_ambiguous_probe(self):
        self.enable_boot_start()
        for blocker in ('pause', 'present', 'partial', 'stale'):
            self.reboot_stopped()
            if blocker == 'pause':
                (wd.STATE / 'paused').touch()
            elif blocker == 'present':
                self.process_absent = False
                self.timeout_status = False
            elif blocker == 'partial':
                self.version = 28
            else:
                self.now += wd.BOOT_WINDOW
            self.advance(1)
            if blocker == 'pause':
                (wd.STATE / 'paused').unlink()
            self.process_absent, self.timeout_status, self.version = True, True, 7
            self.advance(5)
            self.assertFalse(self.actions)

    def test_boot_start_failed_open_not_replayed(self):
        self.enable_boot_start()
        self.reboot_stopped()
        self.fail_open = True
        self.assertEqual(self.advance(2)['last_action']['outcome'], 'TimeoutExpired')
        self.advance(8)
        self.assertEqual(len(self.actions), 1)

    def test_boot_start_rechecks_both_sockets_and_process(self):
        self.enable_boot_start()
        self.reboot_stopped()
        self.advance(1)
        with patch.object(wd, 'probe', side_effect=['refused', 'refused', 'ok', 'ok']):
            self.assertEqual(self.advance(1)['boot_start']['state'], 'closed')
        self.assertFalse(self.actions)

    def test_installs_idempotently_and_rolls_back_failed_bootstrap(self):
        self.assertEqual(wd.install(), 'installed')
        self.assertEqual(wd.install(), 'already_installed')
        plist = wd.HOME / 'Library/LaunchAgents' / (wd.LABEL + '.plist')
        args = plistlib.loads(plist.read_bytes())['ProgramArguments']
        self.assertEqual(args[1], '-S')
        self.assertTrue(Path(args[2]).is_file())
        self.assertEqual(args[-1], '--once')
        old = plist.read_bytes() + b'\n'
        plist.write_bytes(old)
        self.fail_bootstrap = True
        with self.assertRaises(RuntimeError):
            wd.install()
        self.assertTrue(self.loaded)
        self.assertEqual(plist.read_bytes(), old)
        self.assertEqual(next((wd.STATE / 'backups').glob('*/*.plist')).read_bytes(), old)


if __name__ == '__main__':
    unittest.main()
