import base64
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import test_delivery as fixture
from biomerte import assistant_coding as coding, assistant_workspaces as ws, assistant_support as assistant
from biomerte.assistant_source_file import PAGE_BYTES, source_file
from biomerte.store import Fault


class PagedWorkspace(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / 'large.py'
        # A valid UTF-8 code point straddles the first byte-sized page boundary.
        self.original = 'a'*(PAGE_BYTES-1) + 'é' + 'b'*PAGE_BYTES + '\nfirst change\n'
        self.source.write_text(self.original)
        self.source.chmod(0o755)
        self.frame = {'_runtime': {'run_id':'R'}, 'local_attempt': 1,
                      'workspace': {'run_id':'R', 'id':'W','resource':'fixture',
                                    'state':'active','generation':2,'holder':'episode-R'}}
        self.project = {'url':'https://github.com/team/project.git','project':'team/project',
                        'base_commit':'1'*40,'branch':'biome/fixture'}
        self.cfg = {'gitlab_url':'https://github.com','resources':{'workspace':'fixture'}}

    def execute(self,tx,ctx,f,key,act):
        self.assertEqual(act['contract'],'workspace.exec:1')
        ws.check_backlog_action(f,key,act,self.cfg,{'source_request':self.project})
        args=act['inputs']['arguments']
        self.assertEqual(args['holder'],'episode-R')
        self.assertEqual(args['generation'],2)
        try:
            data=source_file(self.root,json.loads(args['argv'][-1]))
        except (OSError, ValueError) as exc:
            data={'error':str(exc)}
        return assistant.outcome(f),{'exit_code':0,'stdout':json.dumps(data)}

    def turn(self, action, content='', **extra):
        self.frame['turn_action'] = dict(action=action,path='large.py',content=content,**extra)
        with patch.object(ws,'execute',self.execute):
            coding.apply_turn(None,None,self.frame)
        return self.frame['last_turn']

    def test_implicit_and_explicit_pages_cover_utf8_file_and_replace_tail_atomically(self):
        text=''
        for i in range(3):
            feedback=self.turn('read',**({'offset':0} if i==0 else {}))
            page=self.frame['recent_files']['large.py']
            self.assertLessEqual(len(page['text'].encode()),PAGE_BYTES)
            self.assertEqual(feedback['offset'],len(text.encode()))
            self.assertEqual(feedback['file_bytes'],len(self.original.encode()))
            text+=page['text']
            self.assertEqual(feedback['next_offset'],None if i==2 else len(text.encode()))
        self.assertEqual(text,self.original)
        self.assertEqual(page['sha256'],hashlib.sha256(self.original.encode()).hexdigest())
        self.turn('replace',content='new tail',old_text='first change')
        self.assertTrue(self.frame['edited'])
        self.assertEqual(self.source.read_text(),self.original.replace('first change','new tail'))
        self.assertEqual(self.source.stat().st_mode & 0o777,0o755)
        self.assertNotIn('large.py',self.frame['recent_files'])
        self.assertEqual(self.turn('read',offset=20)['offset'],20)

    def test_unsafe_ambiguous_or_stale_edits_never_write(self):
        self.turn('read')
        self.assertIn('match exactly once',self.turn('replace',content='x',old_text='aaa')['error'])
        self.assertEqual(self.original,self.source.read_text())
        self.source.write_text('someone else\n'+self.original)
        self.assertIn('changed since',self.turn('replace',content='x',old_text='first change')['error'])
        self.assertEqual(self.source.read_text(),'someone else\n'+self.original)
        (self.root/'.git').mkdir()
        (self.root/'.git/config').write_text('private')
        (self.root/'alias').symlink_to('.git/config')
        for name in ('alias','.git/config','../other'):
            with self.assertRaises((OSError,ValueError)):
                source_file(self.root,{'action':'read','path':name,'offset':0})
        self.frame['turn_action']={'action':'read','path':'large.py','content':''}
        altered=ws.source_file_action(self.frame)
        altered['inputs']['arguments']['argv']=['python3','-c','pass']
        with self.assertRaises(Fault):
            ws.check_backlog_action(self.frame,'development.source_read',altered,self.cfg,{'source_request':self.project})

    def test_inflight_legacy_read_stays_with_original_operation(self):
        raw=self.original.encode()
        self.frame['_operations']={'development.local_read':{'operation':'prior'}}
        self.frame['recent_files']={'large.py':'old first page'}
        self.frame['turn_action']={'action':'read','path':'large.py','content':''}
        def legacy(tx,ctx,f,key,action):
            self.assertEqual(key,'development.local_read')
            self.assertEqual(action['contract'],'workspace.file.read:1')
            f['_operations'].pop(key)
            return assistant.outcome(f),{'stdout':base64.b64encode(raw).decode()}
        with patch.object(ws,'execute',legacy):
            coding.apply_turn(None,None,self.frame)
        self.assertEqual(self.frame['recent_files']['large.py']['sha256'],hashlib.sha256(raw).hexdigest())
        self.assertIsNotNone(self.turn('read')['offset'])


if __name__ == '__main__':
    unittest.main()
