import hashlib
import importlib
import io
import json
import os
from pathlib import Path
import sqlite3
import sys
import tarfile
import tempfile
import time
import types
import unittest
from unittest import mock

HERE=Path(__file__).resolve().parents[1]/'providers/mac-storage'
sys.path.insert(0,str(HERE))
import backup

class MacStorage(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory();self.addCleanup(d.cleanup)
        self.root=Path(d.name)
        self.vault=self.root/'vault.tar'
        self.budget=4*1024**2
        def reserve(p,n):
            with p.open('xb') as f:f.write(b'\0'*n)
        reserve(self.vault,self.budget)
        with self.vault.open('r+b') as f,tarfile.open(fileobj=f,mode='w'):pass
        self.addCleanup(mock.patch.stopall)
        mock.patch.multiple(backup,BASE=self.root,VAULT=self.vault,SACRED=self.budget,allocate=reserve).start()
    def generation(self,value):
        with tempfile.TemporaryDirectory(dir=self.root) as tmpd:
            tmp=Path(tmpd);raw=tmp/'db'
            db=sqlite3.connect(raw)
            db.executescript("create table volume(uuid);insert into volume values('abc');create table demo(value);")
            db.execute('insert into demo values(?)',(value,));db.commit();db.close()
            meta=dict(volume='abc',sha256=hashlib.sha256(raw.read_bytes()).hexdigest(),size=raw.stat().st_size,stamp=[value])
            with tarfile.open(self.vault) as old:
                return backup.publish(raw,meta,old,backup.entries(old),tmp)
    def test_history_restore_and_failed_publication(self):
        a=self.generation('first');b=self.generation('second')
        self.assertEqual(self.vault.stat().st_size,self.budget)
        with mock.patch.object(backup.os,'replace',side_effect=OSError('simulated full disk')):
            with self.assertRaises(OSError):self.generation('third')
        for row,value in [(a,'first'),(b,'second')]:
            dest=self.root/(value+'.sqlite');backup.restore(dest,row['id'],self.vault)
            with sqlite3.connect(dest) as db:self.assertEqual(db.execute('select value from demo').fetchone(),(value,))
            self.assertEqual(hashlib.sha256(dest.read_bytes()).hexdigest(),row['sha256'])
            with self.assertRaises(FileExistsError):backup.restore(dest,row['id'],self.vault)
    def test_corruption_refuses_restore(self):
        g=self.generation('trusted')
        with tarfile.open(self.vault) as ar:offset=ar.getmember(g['file']).offset_data
        with self.vault.open('r+b') as f:f.seek(offset);f.write(b'BAD!')
        target=self.root/'bad.sqlite'
        with self.assertRaises(OSError):backup.restore(target,g['id'],self.vault)
        self.assertFalse(target.exists())

    def test_interrupted_source_block_uses_next_pinned_route(self):
        generation = self.generation('verified')
        config = self.root / 'config.json'
        health = self.root / 'health.json'
        config.write_text(json.dumps({'hosts': ['first', 'second'], 'volume': 'abc'}))
        health.write_text(json.dumps({'generation': generation['id'], 'verified_at': time.time(),
                                     'stamp': generation['stamp']}))
        new_hash = hashlib.sha256(b'xyz').hexdigest()
        header = json.dumps({'volume': 'abc', 'size': 3, 'chunks': [new_hash]}).encode() + b'\n'

        def response(data):
            child = mock.MagicMock()
            child.__enter__.return_value = child
            child.stdout = io.BytesIO(data)
            child.stdin = io.BytesIO()
            child.wait.return_value = 0
            return child

        with mock.patch.multiple(backup, CONFIG=config, HEALTH=health):
            with mock.patch.object(backup.subprocess, 'Popen', side_effect=[
                response(header + b'x'), response(b'{"same":true,"volume":"abc"}\n')
            ]) as ssh:
                backup.sync()
            self.assertEqual([c.args[0][-2] for c in ssh.call_args_list], ['pi@first', 'pi@second'])
            result = json.loads(health.read_text())
            self.assertEqual((result['generation'], result['state']), (generation['id'], 'current'))

            with mock.patch.object(backup.subprocess, 'Popen', side_effect=[
                response(b''), response(b''), response(b'{"same":true,"volume":"abc"}\n')
            ]) as ssh, mock.patch.object(backup.time, 'sleep') as sleep:
                backup.sync()
                self.assertEqual([c.args[0][-2] for c in ssh.call_args_list], ['pi@first', 'pi@second', 'pi@first'])
                sleep.assert_called_once_with(3)
            result = json.loads(health.read_text())
            self.assertEqual((result['generation'], result['state']), (generation['id'], 'current'))
            self.assertEqual(list(self.root.glob('.sync-*')), [])

            with mock.patch.object(backup.subprocess, 'Popen', side_effect=[
                response(data) for _ in range(3) for data in (b'', b'not json\n')
            ]), mock.patch.object(backup.time, 'sleep') as sleep:
                with self.assertRaisesRegex(RuntimeError, 'first: .*without a snapshot header.*second: Invalid snapshot header'):
                    backup.sync()
                self.assertEqual(sleep.call_args_list, [mock.call(3), mock.call(12)])
            self.assertEqual(json.loads(health.read_text())['last_success'], result['last_success'])

            with mock.patch.object(backup.subprocess, 'Popen', return_value=response(header + b'bad')) as ssh:
                with self.assertRaisesRegex(ValueError, 'Corrupt source block'):
                    backup.sync()
                self.assertEqual(ssh.call_count, 1)
    def test_registration_resumes_the_same_definition_and_request_after_overload(self):
        with mock.patch.dict(sys.modules, {'mac_provider': types.ModuleType('mac_provider')}):
            provider = importlib.import_module('provider')
        remote = mock.Mock()
        errors = []
        for status in (429, 503):
            error = RuntimeError('controller admission failed')
            error.status = status
            errors.append(error)
        remote.call.side_effect = [None, *errors, ConnectionError('lost reply'), None]
        with mock.patch.object(provider.time, 'sleep') as sleep:
            for definition in ({'name': 'first'}, {'name': 'second'}):
                provider.register_definition(remote, definition)
        calls = [call.args for call in remote.call.call_args_list]
        self.assertEqual([args[1]['name'] for args in calls], ['first'] + ['second'] * 4)
        self.assertEqual(len({args[2] for args in calls[1:]}), 1)
        self.assertNotEqual(calls[0][2], calls[1][2])
        self.assertEqual(sleep.call_args_list, [mock.call(2), mock.call(4), mock.call(8)])
        forbidden = RuntimeError('forbidden')
        forbidden.status = 403
        remote.call.side_effect = forbidden
        with self.assertRaisesRegex(RuntimeError, 'forbidden'), mock.patch.object(provider.time, 'sleep') as sleep:
            provider.register_definition(remote, {'name': 'restricted'})
        sleep.assert_not_called()
    def test_namespace_bound_paths_and_handles(self):
        with mock.patch.dict(sys.modules,{'mac_provider':types.ModuleType('mac_provider')}):
            p=importlib.import_module('provider')
        import volumes
        with mock.patch.multiple(p,BASE=self.root,MOUNT=self.root,mounted=lambda:True), \
             mock.patch.multiple(volumes,BASE=self.root,MOUNT=self.root,mounted=lambda:True):
            for ns in ('one','two'):self.assertTrue(p.operation('create',{'namespace':ns})['ok'])
            self.assertEqual(p.operation('list',{'path':'/'})['error'],'INVALID_NAMESPACE')
            self.assertEqual(p.operation('open',{'namespace':'one','path':'../two/x','mode':'w'})['error'],'INVALID_PATH')
            h=p.operation('open',{'namespace':'one','path':'/x','mode':'x+'})['result']['handle']
            self.assertEqual(p.operation('write',{'namespace':'two','handle':h,'data':'YQ=='})['error'],'INVALID_HANDLE')
            self.assertFalse(p.operation('exists',{'namespace':'two','path':'/x'})['result']['exists'])
            self.assertEqual(p.operation('remove',{'namespace':'one'})['error'],'NAMESPACE_NOT_EMPTY')
        with mock.patch.object(p,'mounted',return_value=False):
            self.assertEqual(p.operation('create',{'namespace':'oops'})['error'],'WORKSPACE_OFFLINE')
