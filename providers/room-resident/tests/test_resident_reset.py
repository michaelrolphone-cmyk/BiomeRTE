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

    def test_owner_app_configuration_survives_reset_and_remains_separate(self):
        from types import SimpleNamespace
        import brain
        import resident_interface
        package='org.example.paint'
        body='Prefer landscape painting tutorials.\nKeep comments relevant. 🎨'
        route='http://127.0.0.1:%s/api/personality-instructions' % self.http.server_port
        def call(role,**payload):
            h={'Authorization':'Bearer '+self.app.keys[role],'Content-Type':'application/json'}
            with urlopen(Request(route,json.dumps(payload).encode(),h),timeout=5) as r:
                return json.load(r)
        self.assertEqual(call('owner',operation='read-owner-app-instructions'),{'apps':{}})
        for role in ('coach','renderer','phone'):
            with self.assertRaises(HTTPError):
                call(role,operation='save-owner-app-instructions',package=package,instructions=body)
        self.assertEqual(call('owner',operation='save-owner-app-instructions',package=package,instructions=body)['apps'][package],body)
        self.assertEqual(call('owner',operation='save-owner-app-instructions',package='org.example.notes',instructions='Draft an outline')['apps'][package],body)
        self.assertEqual(self.app.world.vault.search('landscape'),[])
        with self.app.world.lock,self.app.world.db:
            self.app.world.vault._remember('ordinary memory',1)
        reset.clear_history(self.data,list(reset.CATEGORIES))
        self.assertEqual(resident_interface.read_owner_app_instructions(self.data)[package],body)
        self.assertEqual(self.app.world.vault.search(),[])
        cfg=dict(model='local',vision=False,personality='')
        obs=dict(available={'phone':['tap']},android={'package':package,'nodes':[]},thinkingDepth='quick')
        _,_,ctx,_=brain.resident_payload(cfg,obs,None,None,None,'local',SimpleNamespace(data=self.data))
        self.assertEqual(ctx['ownerAppInstructions']['instructions'],body)
        obs['android']['package']='org.example.other'
        _,_,ctx,_=brain.resident_payload(cfg,obs,None,None,None,'local',SimpleNamespace(data=self.data))
        self.assertNotIn('ownerAppInstructions',ctx)
        self.assertNotIn(package,call('owner',operation='save-owner-app-instructions',package=package,instructions='')['apps'])
        self.assertEqual(resident_interface.read_owner_app_instructions(self.data),{'org.example.notes':'Draft an outline'})

    def test_owner_restart(self):
        w = self.app.world
        with w.db:
            w.s.update(turns=4, intent='old', phoneTask={'old': True}, readThrough=1, graspSkills={'phone':{'tries':4}}, repertoire={'wink':{'steps':[1]}}, motorSkills={'dance':{'model':[1,2]}}, visualNotes={'dance':{'views':4}}, actionEffects={'brush':{'samples':5}}, lastPractice={'name':'dance'})
            w.persist()
            w.db.execute("INSERT INTO messages(sender,body,stamp) VALUES('owner','old',1)")
            w.db.execute("INSERT INTO journal(note,stamp) VALUES('old',1)")
            w.db.execute("INSERT INTO memories(note,stamp) VALUES('old',1)")
            w.db.execute("INSERT INTO photos VALUES('kept',X'01','renderer')")
            w.vault._remember('old memory', 1)
        w.vault.export()
        ticket = self.post(operation='reset-status')['challenge']
        body = dict(operation='reset-resident', confirm=ticket, selected=list(reset.CATEGORIES))
        for role in ('coach','renderer','phone'):
            with self.assertRaises(HTTPError):
                self.post(role, **body)
        self.assertEqual('invalid', self.post(operation='reset-resident')['status'])
        for invalid in ([],['skills'],['notes','notes'],['notes',{}]):
            self.assertEqual('invalid',self.post(operation='reset-resident',confirm=ticket,selected=invalid)['status'])
        self.assertEqual('invalid',self.post(operation='reset-resident',confirm=ticket)['status'])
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
        for key,value in {'graspSkills':{'phone':{'tries':4}},'repertoire':{'wink':{'steps':[1]}},'motorSkills':{'dance':{'model':[1,2]}},'visualNotes':{'dance':{'views':4}},'actionEffects':{'brush':{'samples':5}},'lastPractice':{'name':'dance'}}.items():
            self.assertEqual(w.s[key],value,key)
        self.assertTrue(w.db.execute('SELECT 1 FROM photos').fetchone())
        self.assertFalse(list((self.data/'Memory').glob('Note-*.md')))


    def test_each_category_is_independent_and_skills_survive(self):
        import sqlite3
        from itertools import combinations
        skills=dict(graspSkills={'phone':{'successes':8}},repertoire={'wink':{'steps':[1,2]}},
                    motorSkills={'dance':{'model':[1,2,3]}},visualNotes={'dance':{'examples':[1]}},
                    actionEffects={'brush':{'samples':4}},lastPractice={'name':'dance'})
        for count in range(1,len(reset.CATEGORIES)+1):
            for selected in combinations(reset.CATEGORIES,count):
                with self.subTest(selected=selected), tempfile.TemporaryDirectory() as tmp:
                    data=Path(tmp)
                    w=server.Resident(data).world
                    with w.db:
                        w.s.update(skills)
                        w.s.update(readThrough=5,turns=7,phoneTask={'goal':'old'},
                                   purpose={'goal':'old'},residentMind={'goal':'old'})
                        w.persist()
                        w.db.execute("INSERT INTO messages(sender,body,stamp) VALUES('owner','old',1)")
                        w.db.execute("INSERT INTO journal(note,stamp) VALUES('old',1)")
                        w.db.execute("INSERT INTO photos VALUES('kept',X'01','renderer')")
                        w.vault._remember('old memory',1)
                        w.db.execute("INSERT INTO app_guides VALUES(1,'example.app')")
                        w.db.execute("CREATE TABLE IF NOT EXISTS model_calls(id INTEGER PRIMARY KEY)")
                        w.db.execute("INSERT INTO model_calls(id) VALUES(1)")
                    w.vault.export()
                    (data/'personality-instructions.txt').write_text('owner setting')
                    w.db.close()
                    reset.clear_history(data,list(selected))
                    with sqlite3.connect(data/'room.sqlite') as db:
                        state=json.loads(db.execute("SELECT data FROM state WHERE id=1").fetchone()[0])
                        for key,value in skills.items(): self.assertEqual(state[key],value)
                        for table,category in (('vault_notes','notes'),('app_guides','notes'),
                                               ('messages','conversation'),('journal','logs'),('model_calls','logs')):
                            self.assertEqual(bool(db.execute("SELECT 1 FROM "+table).fetchone()),category not in selected,table)
                        self.assertEqual(state['readThrough'],0 if 'conversation' in selected else 5)
                        self.assertEqual('purpose' in state,'thoughts' not in selected)
                        self.assertEqual('residentMind' in state,'thoughts' not in selected)
                        self.assertEqual('phoneTask' in state,'thoughts' not in selected)
                        self.assertTrue(db.execute("SELECT 1 FROM photos").fetchone())
                    self.assertEqual((data/'personality-instructions.txt').read_text(),'owner setting')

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
