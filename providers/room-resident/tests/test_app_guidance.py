import unittest
import tempfile
from pathlib import Path
import json

import app_notes
import phone_control as android
import phone_tasks as tasks
from world import World

NEWS='com.example.news'
OTHER='com.android.chrome'


class AppGuidance(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path=Path(folder.name)/'room.sqlite'
        self.now=100
        self.w=World(self.path,self.now,portrait=True)
        self.addCleanup(self.w.db.close)
        self.w.s['phoneHeld']=True
        self.screen(android.ROOM)

    def screen(self,package):
        self.now+=2
        self.ui=dict(view=format(self.now,'064x'),device='play',
                     apps=[NEWS,OTHER,android.PLAY,android.ROOM],package=package,
                     internet=True,nodes=[],canReplace=True)
        self.w.handset(self.ui,self.now)

    def read(self,text):
        self.w.inbox(text,'owner-request-'+str(self.now),self.now)
        uid=self.w.begin(dict(action='read'),self.now)
        self.now+=3
        self.w.phone(self.now)
        self.w.ack(dict(id=uid,ok=True),self.now)

    def test_handoff(self):
        self.read('Install the news app')
        old=self.w.s['phoneTask']
        old.update(package=NEWS,history=['Install from Play'],proof={'at':0})
        self.read('Now use it to find the sports section')
        task=self.w.s['phoneTask']
        self.assertNotEqual(old['id'],task['id'])
        self.assertEqual((task['package'],task['kind']),(NEWS,'use'))
        self.assertNotIn('proof',task)
        obs=self.w.observe(self.now)
        self.assertEqual(tasks.next_step(obs['phoneTask'],obs['android'])['target'],'open')
        app_notes.focus(obs)
        self.assertEqual(len(obs['conversation']),1)
        self.assertNotIn('install',json.dumps([obs[k] for k in ('phoneTask','intent','last','memories','conversation')]).lower())
        self.assertFalse(app_notes.guidance(self.w.vault,NEWS))
        with self.assertRaises(ValueError):
            tasks.begin(self.w.s,{},dict(action='phone',target='store'),self.ui,self.now)

    def test_scope(self):
        self.screen(NEWS)
        lesson='When using this app, always start with Sports'
        self.read(lesson)
        self.assertFalse(self.w.s.get('phoneTask'))
        self.assertEqual(self.w.observe(self.now)['appGuidance'],[lesson])
        self.screen(OTHER)
        self.assertEqual(self.w.observe(self.now)['appGuidance'],[])
        self.assertFalse(any(m['note']==lesson for m in self.w.vault.recall('Sports')))
        fresh=World(self.path,self.now,portrait=True)
        self.addCleanup(fresh.db.close)
        self.assertEqual(app_notes.guidance(fresh.vault,NEWS),[lesson])
        ident=fresh.db.execute('SELECT note_id FROM app_guides').fetchone()[0]
        fresh.vault.apply(dict(note=dict(op='revise',id=ident,body='Use Local')),self.now+1,owner=True)
        self.assertEqual(app_notes.guidance(fresh.vault,NEWS),['Use Local'])
        fresh.vault.apply(dict(note=dict(op='archive',id=ident)),self.now+2,owner=True)
        self.assertEqual(app_notes.guidance(fresh.vault,NEWS),[])

    def test_app_switch(self):
        self.screen(NEWS)
        self.read('In Chrome always use the bookmarks menu')
        self.assertFalse(app_notes.guidance(self.w.vault,NEWS))
        self.read('Use Chrome to check the weather')
        self.assertEqual(self.w.s['phoneTask']['package'],OTHER)
        self.assertEqual(len(self.w.observe(self.now)['appGuidance']),1)

    def test_private_and_temporary(self):
        for text in ('Remember the password is 123456','Install News','Tap Sports this time',
                     'Search News for how to ski','Search News for always sunny'):
            app_notes.teach(self.w.vault,text,NEWS,self.now)
        self.assertEqual(app_notes.guidance(self.w.vault,NEWS),[])

    def test_completed_then_teach_then_use(self):
        self.read('Install News')
        old=self.w.s['phoneTask']
        old.update(package=NEWS,status='done')
        self.read('When you use it, always choose Local first')
        self.read('In it, check the weather')
        obs=self.w.observe(self.now)
        self.assertEqual(obs['phoneTask']['package'],NEWS)
        self.assertEqual(obs['appGuidance'],['When you use it, always choose Local first'])
        self.assertEqual(obs['phoneTask']['requestText'],'In it, check the weather')

    def test_unrelated_memory(self):
        self.screen(NEWS)
        self.read('Remember my favorite color is blue')
        self.assertFalse(app_notes.guidance(self.w.vault,NEWS))
