import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch, MagicMock
from urllib.request import Request, urlopen
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server
import resident_reset as reset


class ResetTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name)
        self.start()

    def start(self):
        self.app = server.Resident(self.data)
        self.http = server.Server(self.app, 0)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def tearDown(self):
        self.http.shutdown()
        self.http.server_close()
        self.app.world.db.close()

    def post(self, role='owner', **body):
        url = 'http://127.0.0.1:%s/api/memory' % self.http.server_port
        headers = {'Authorization': 'Bearer ' + self.app.keys[role],
                   'Content-Type': 'application/json'}
        with urlopen(Request(url, json.dumps(body).encode(), headers), timeout=5) as r:
            return json.load(r)

    def test_model_log(self):
        import brain
        import model_log
        import base64
        import io
        def call(data):
            with patch.object(brain.LOCAL,'open',return_value=io.BytesIO(data)) as client:
                brain._infer({'model':'fixture'}, {'Authorization':'Bearer header-only'},
                             'test system', {'intent':'x'*210000}, 'decision', self.app)
                return client.call_args.args[0].data
        def read(row,field):
            length = row['inputBytes' if field=='request' else 'outputBytes']
            result = b''
            while len(result)<length:
                part = self.post(operation='model-log',field=field,id=row['id'],offset=len(result))
                result += base64.b64decode(part['bytes'])
            return result
        reply = b' { "choices": [{"message":{"content":"{}"}}] } '
        payload = call(reply)
        row = self.post(operation='model-log')['calls'][0]
        self.assertEqual(read(row,'request'),payload)
        self.assertNotIn(b'header-only',payload)
        self.assertEqual(read(row,'response'),reply)
        for role in ('coach','phone','renderer'):
            with self.assertRaises(HTTPError):
                self.post(role,operation='model-log')
        with self.assertRaises(ValueError):
            call(b'not JSON')
        row = self.post(operation='model-log')['calls'][0]
        self.assertEqual(read(row,'response'),b'not JSON')
        self.assertTrue(row['error'])
        with patch.object(model_log,'LIMIT',1):
            call(reply)
        self.assertEqual(len(self.post(operation='model-log')['calls']),1)
        reset.clear_history(self.data)
        self.assertEqual(self.post(operation='model-log')['calls'],[])

    def test_owner_restart(self):
        w = self.app.world
        with w.db:
            w.s.update(turns=4, intent='old', phoneTask={'old': True}, readThrough=1)
            w.persist()
            w.db.execute("INSERT INTO messages(sender,body,stamp) VALUES('owner','old',1)")
            w.db.execute("INSERT INTO journal(note,stamp) VALUES('old',1)")
            w.db.execute("INSERT INTO memories(note,stamp) VALUES('old',1)")
            w.db.execute("INSERT INTO photos VALUES('kept',X'01','renderer')")
            w.vault._remember('old memory', 1)
        w.vault.export()
        ticket = self.post(operation='reset-status')['challenge']
        body = dict(operation='reset-resident', confirm=ticket)
        for role in ('coach','renderer','phone'):
            with self.assertRaises(HTTPError):
                self.post(role, **body)
        self.assertEqual('invalid', self.post(operation='reset-resident')['status'])
        self.assertFalse(self.app.stop.is_set())
        self.assertEqual('pending', self.post(**body)['status'])
        self.assertTrue(self.app.stop.is_set())
        self.tearDown()
        with patch.object(reset, 'cold_start') as cold:
            reset.resume(self.data)
            reset.resume(self.data)
            cold.assert_not_called()
        self.start()
        self.assertEqual('model', self.post(operation='reset-status')['status'])
        entered, release = threading.Event(), threading.Event()
        def slow(data):
            entered.set()
            release.wait(5)
        def run(fn):
            thread = threading.Thread(target=fn, daemon=True)
            thread.start()
            return thread
        brain = MagicMock()
        with patch.object(reset, 'cold_start', side_effect=slow) as cold:
            threads = reset.start_workers(self.app, run, brain)
            try:
                self.assertTrue(entered.wait(2))
                self.assertEqual('model', self.post(operation='reset-status')['status'])
                with urlopen('http://127.0.0.1:%s/' % self.http.server_port, timeout=3) as reply:
                    self.assertEqual(reply.status,200)
                brain.loop.assert_not_called()
                brain.shortcuts.assert_not_called()
            finally:
                release.set()
                for thread in threads:
                    thread.join(2)
            cold.assert_called_once()
        brain.loop.assert_called_once()
        brain.shortcuts.assert_called_once()
        self.assertEqual('complete', self.post(operation='reset-status')['status'])
        self.assertEqual('invalid', self.post(**body)['status'])
        w = self.app.world
        for t in reset.TABLES:
            if t != 'vault_files':
                self.assertFalse(w.db.execute('SELECT 1 FROM '+t).fetchone(), t)
        self.assertEqual((0,0,''), (w.s['turns'],w.s['readThrough'],w.s['intent']))
        self.assertFalse(w.s.get('phoneTask'))
        self.assertTrue(w.db.execute('SELECT 1 FROM photos').fetchone())
        self.assertFalse(list((self.data/'Memory').glob('Note-*.md')))


    def test_cold_start(self):
        runtime = MagicMock()
        module = MagicMock()
        module.ModelRuntime.return_value = runtime
        runtime.slot.return_value.__enter__.return_value = 'qwen3.5-9b'
        runtime.models.models.return_value = []
        with patch.dict(sys.modules, model_runtime=module), patch.object(sys, 'path', sys.path.copy()):
            reset.cold_start(self.data)
            runtime.models.lm.assert_called_once_with('/api/v1/models/unload', {'instance_id':'qwen3.5-9b'})
            runtime.models.select.assert_called_once_with('qwen3.5-9b')
            runtime.models.models.return_value = [{'loaded_instances':[{'id':'qwen3.5-9b'}]}]
            with self.assertRaises(RuntimeError):
                reset.cold_start(self.data)

    def test_failure(self):
        reset.record(self.data, 'test', 'pending')
        with patch.object(reset, 'clear_history', side_effect=RuntimeError), patch.object(reset, 'cold_start') as wipe, patch('traceback.print_exc'):
            reset.resume(self.data)
            wipe.assert_not_called()
        self.assertEqual('failed', reset.read(self.data)['status'])


if __name__ == '__main__':
    unittest.main()
