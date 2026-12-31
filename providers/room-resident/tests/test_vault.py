"""Local memory, linked retrieval, transaction boundaries and privacy."""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import vault
from vault import Vault


class NotebookTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'room.sqlite'
        self.open()

    def open(self):
        self.db=sqlite3.connect(self.path)
        self.db.row_factory=sqlite3.Row
        self.addCleanup(self.db.close)
        with self.db:
            self.v=Vault(self.db,self.path)

    def act(self,op,t=10,**fields):
        with self.db:
            return self.v.apply({'action':'memory','target':op,'note':fields},t)

    def test_incidental_body_only_and_explicit_blank_title(self):
        # Incidental note with the same shape as the actual model failure.
        body='I learned where the brush is. I can reach it and test how it moves next.'
        with self.db:
            result=self.v.apply({'action':'move_object','target':'brush','note':{'kind':'skill','body':body}},10)
        self.assertEqual(result,'Saved note #1')
        self.assertEqual(self.v._get(1)['note'],body)
        self.assertEqual(self.v._get(1)['kind'],'skill')
        self.assertTrue(self.v._get(1)['title'])
        self.assertEqual(self.act('save',title='   ',kind='skill',body='The handle fits in my hand.'),'Saved note #2')
        self.assertEqual(self.v._get(2)['note'],'The handle fits in my hand.')
        self.assertEqual(self.act('save',kind='skill',body=body),'Saved note #1')
    def test_full_reflection_body_survives_storage_retrieval_and_revision(self):
        # Exercise the same automatic episode storage used by brain.deliver.
        body=('A previous attempt failed; I tried something new.  🌱\n'*40)+'Final observation, not truncated.'
        with self.db:
            episode=self.v.episode('Resident observation',body,10)
        self.assertIsNotNone(episode)
        self.assertEqual(self.v._get(episode)['note'],body)
        self.assertEqual(self.v.search('#'+str(episode))[0]['note'],body)
        self.assertEqual(self.v.episode('Resident observation',body,11),episode)
        self.act('save',title='Long skill',kind='skill',body=body)
        self.assertEqual(self.v._get(episode+1)['note'],body)
        revised=body+' More evidence.'
        self.act('revise',id=episode+1,body=revised)
        self.assertEqual(self.v._get(episode+1)['note'],revised)
        with self.assertRaises(ValueError):self.act('save',body='   ')

    def test_derived_title_collision_does_not_overwrite_distinct_bodies(self):
        base='I learned the brush positions by moving them around the vanity table and looking closely. '
        first=base+'The handle faces left.'
        second=base+'The handle faces right.'
        self.act('save',kind='skill',body=first)
        self.act('save',kind='skill',body=second)
        a,b=self.v._get(1),self.v._get(2)
        self.assertNotEqual(a['title'],b['title'])
        self.assertEqual((a['note'],b['note']),(first,second))
        self.assertEqual(self.act('save',kind='skill',body=second),'Saved note #2')
        with self.assertRaises(vault.NoteError):
            self.act('save',title=a['title'],body='Unrelated',kind='skill')
        self.assertEqual(self.v._get(1)['note'],first)
    def test_missing_title_does_not_relax_content_checks(self):
        self.act('save',body='https://example.invalid')
        with self.assertRaises(ValueError):self.act('save',body='')
        self.assertEqual(self.v.stats()['active'],1)
    def test_owner_delete_and_retirement(self):
        title='Android · Use TikTok'
        with self.db:
            i=self.v.project(title,'Inspect the phone',10)
            self.v.episode('Outcome','A separate note',11,[i])
        self.v.export()
        old=self.v.owner_search('#1')[0]
        edit=dict(op='delete',id=i,version=old['version'])
        with self.assertRaises(ValueError):
            self.v.owner_edit(dict(edit,version='stale'),12)
        with self.db:self.v.owner_edit(edit,12)
        self.v.export()
        self.assertFalse((self.v.root/'Note-000001.md').exists())
        self.assertFalse(self.v.search('Inspect'))
        self.assertEqual(self.v.stats()['archived'],0)
        self.assertFalse(self.v.search('#2')[0]['links'])
        self.open()
        self.assertIsNone(self.v.project(title,'Another step',13))
        self.assertIsNone(self.v._remember('Inspect the phone',14))
        self.assertEqual(len(self.v.search()),1)

    def test_notes_accept_literal_numbers_and_terms(self):
        note=dict(op='save',title='Camera',body='3200K at 2160×3840',kind='skill')
        with self.db:self.v.owner_edit(note,10)
        self.act('save',title='Android',body='PIN label describes the keyboard')
        self.act('save',title='Literal markup',body='<strong>literal</strong>')
        self.assertEqual(self.v.stats()['active'],3)
        self.v.export()
        self.assertIn('&lt;strong&gt;', (self.v.root/'Note-000003.md').read_text())

    def test_owner_edit_conflicts_retirement_and_links(self):
        self.act('save',title='A goal',body='An old fact')
        self.act('save',title='Related',body='An independent note',links=[1])
        old=self.v.owner_search('#1')[0]
        self.assertNotIn('version',self.v.recall('#1')[0])
        with self.db:
            self.v.owner_edit(dict(op='revise',id=1,version=old['version'],title='Corrected',body='A corrected fact',kind='preference'),20)
        new=self.v.owner_search('#1')[0]
        self.assertNotEqual(old['version'],new['version'])
        self.assertEqual(new['backlinks'],[dict(id=2,title='Related')])
        self.assertEqual(new['kind'],'preference')
        with self.assertRaises(ValueError),self.db:
            self.v.owner_edit(dict(op='archive',id=1,version=old['version']),21)
        with self.db:
            self.v.apply({'remember':'An old fact'},22)
        self.assertFalse(self.v.search('old'))
        with self.db:
            self.v.owner_edit(dict(op='archive',id=1,version=new['version']),23)
        self.assertFalse(self.v.search('#1'))
        self.assertFalse(self.v.search('#2')[0]['links'])
        with self.db:
            self.v.owner_edit(dict(op='save',title='New note',body='New useful knowledge',kind='skill'),24)
        self.assertEqual(self.v.search('useful')[0]['kind'],'skill')
        with self.assertRaises(ValueError),self.db:
            self.v.owner_edit(dict(op='save',title='bad',body='',kind='fact'),25)

    def test_linked_notes_export_aliases_and_backlinks(self):
        self.act('save',title='My hikes',body='Plan a trip to the mountains.',kind='goal')
        self.act('save',title='Equipment',kind='project',links=[1],body='Pack a day bag.')
        self.assertEqual(self.v.stats()['linked'],1)
        self.assertEqual(self.v.export(),3)
        self.assertEqual(self.v.export(),0)
        self.assertTrue(self.v.stats()['exported'])
        root=self.v.root
        self.assertIn('[[Note-000001|My hikes]]',(root/'Note-000002.md').read_text())
        self.assertIn('[[Note-000002|Equipment]]',(root/'Note-000001.md').read_text())
        self.assertIn('## Goals',(root/'Home.md').read_text())
        self.assertEqual(root.stat().st_mode & 0o077,0)
        self.assertEqual((root/'Note-000001.md').stat().st_mode & 0o077,0)
        self.assertEqual(self.v.search('#1')[0]['backlinks'],[dict(id=2,title='Equipment')])
        self.assertEqual(self.v.search('#2')[0]['links'],[dict(id=1,title='My hikes')])
        self.assertEqual([n['id'] for n in self.v.recall('mountains',2)],[1,2])

    def test_focus_persists_across_restart_and_owner_search_is_independent(self):
        self.act('save',title='Robin',body='Likes pottery',kind='person')
        with self.db:
            for i in range(30):
                self.v.apply(dict(remember=f'Study watercolor {i}'),15+i)
        self.assertEqual(self.act('recall',query='pottery'),'Found 1 matching notes')
        self.db.close()
        self.open()
        self.v.search('watercolor')
        self.assertEqual(self.v.recall('watercolor')[0]['title'],'Robin')
        with self.db:
            self.v.apply(dict(action='wait'),80)
        self.assertNotIn('Robin',[r['title'] for r in self.v.recall('watercolor')])
        self.assertEqual(self.v.recall('pottery')[0]['title'],'Robin')
        self.assertEqual(self.act('recall',id=1),'Found 1 matching notes')
        self.assertEqual(self.act('recall',id=400),'Found 0 matching notes')
        self.assertEqual(len(self.v.recall('',4)),4)

    def test_automatic_relationships_and_implicit_corrections(self):
        self.act('save',kind='person',title='Mira',body='We both draw.')
        with self.db:
            self.v.apply({'remember':'Mira collects stamps'},1)
            self.v.apply({'remember':'A new recipe for cherry pie'},2)
        self.assertEqual(self.v.search('#2')[0]['links'],[{'id':1,'title':'Mira'}])
        self.assertEqual(self.v.search('#3')[0]['links'],[])
        self.act('revise',id=2,body='Mira collects shells')
        self.db.close()
        self.open()
        with self.db:
            self.v.apply({'remember':'Mira collects stamps'},3)
        self.assertFalse(self.v.search('stamps'))
        self.assertEqual(self.v.search('shells')[0]['title'],'Mira collects shells')
        self.act('archive',id=2)
        with self.db:
            self.v.apply({'remember':'Mira collects shells'},4)
        self.assertFalse(self.v.search('shells'))
        self.act('save',title='Collections',body='Mira collects shells',links=[])
        self.assertEqual(self.v.search('shells')[0]['links'],[])

    def test_revision_reindexes_and_archive_removes_published_notes_and_edges(self):
        self.act('save',title='Robin',body='Likes pottery')
        self.act('save',title='Weekend',body='Meet for coffee',links=[1])
        self.v.export()
        with self.assertRaises(ValueError): self.act('save',title='Robin',body='New thought')
        self.act('revise',id=1,title='Alex',body='Likes gardening')
        self.v.export()
        self.assertFalse(self.v.search('pottery'))
        self.assertEqual(self.v.search('gardening')[0]['id'],1)
        self.assertIn('|Alex]]',(self.v.root/'Note-000002.md').read_text())
        self.act('archive',id=1)
        self.v.export()
        self.assertFalse((self.v.root/'Note-000001.md').exists())
        self.assertFalse(self.v.search('gardening'))
        self.assertFalse(self.v.search('#2')[0]['links'])
        self.assertEqual(self.v.stats()['archived'],1)
        self.assertNotIn('|Alex]]',(self.v.root/'Note-000002.md').read_text())
        with self.assertRaises(ValueError): self.act('revise',id=1,body='Reinsert')

    def test_no_partial_edit_or_io_before_commit(self):
        self.v.export()
        with self.assertRaisesRegex(ValueError,'abort'):
            with self.db:
                self.v.apply(dict(remember='Look for a bookshop'),42)
                self.assertEqual(self.v.export(),0)
                self.assertFalse((self.v.root/'Note-000001.md').exists())
                raise ValueError('abort')
        self.assertFalse(self.v.search('bookshop'))
        self.assertEqual(self.v.stats()['pending'],0)
        for i,links in enumerate(([100], [None], [True], '1', [2**80])):
            result=self.act('save',title='Reference fixture '+str(i),body='Preserve complete note',links=links)
            self.assertIn('unresolved reference',result)
            note=self.v._get(i+1)
            self.assertEqual(note['note'],'Preserve complete note')
        self.assertEqual(self.v.stats()['active'],5)

    def test_mixed_reference_namespaces_never_reject_body(self):
        import resident_experience
        with self.db:
            resident_experience.initialize(self.db,{})
            for step in range(12):resident_experience.put(self.db,dict(action='fixture',step=step))
        for n in range(10):self.act('save',title='Note '+str(n),body='Data '+str(n))
        body='Original memory, all characters retained.'
        result=self.act('save',title='Mixed links',body=body,links=[1,11,12,999999],experienceRefs=[2])
        note=self.v._get(11)
        self.assertEqual(note['note'],body)
        self.assertEqual([r['id'] for r in note['links']],[1])
        self.assertEqual(note['experienceRefs'],[2,11,12])
        self.assertEqual(note['unresolvedRefs'][0]['value'],999999)
        self.assertIn('resolved 2 reference',result)
        self.act('revise',id=note['id'],body=body+' Updated.',links=list(range(1,11)))
        revised=self.v._get(note['id'],-1)
        self.assertEqual(len(revised['links']),10)
        self.assertEqual(revised['experienceRefs'],[2,11,12])
        self.act('revise',id=note['id'],body=body,links=[9999999])
        self.assertEqual(len(self.v._get(note['id'],-1)['links']),10)

    def test_legacy_migration_is_once_and_never_resurrects_archived_notes(self):
        p=self.path.with_name('previous.db')
        with sqlite3.connect(p) as db:
            db.execute('CREATE TABLE memories(id INTEGER PRIMARY KEY,stamp REAL,note TEXT)')
            for text in ['A favorite tea is mint','A favorite tea is mint','Camera exposure 3200K']:
                db.execute('INSERT INTO memories(stamp,note) VALUES(?,?)',(13,text))
            v=Vault(db,p)
            self.assertEqual(v.stats()['active'],2)
            self.assertEqual(v.recall('tea')[0]['note'],'A favorite tea is mint')
            v.apply(dict(action='memory',target='archive',note=dict(id=1)),90)
        with db:
            self.assertEqual(Vault(db,p).stats()['active'],1)
        db.close()

    def test_milestones_retained_with_stable_project_and_no_duplicate_progress(self):
        with self.db:
            project=self.v.project('Art project','Find drawing app',10)
            self.assertEqual(project,self.v.project('Art project','Drawing app open',20))
            a=self.v.episode('Progress','Installed drawing app',30,links=[project])
            self.assertEqual(a,self.v.episode('Progress','Installed drawing app',31))
            self.v.episode('Progress','Started sketch',40,links=[project])
            self.v.episode('Progress','Exported sketch',50,links=[project])
        self.assertEqual(self.v.stats()['active'],4)
        self.assertTrue(self.v.search('#'+str(a)))
        self.assertEqual(self.v.search('#1')[0]['note'],'Drawing app open')
        self.assertEqual(len(self.v.search('#1')[0]['backlinks']),3)
        with self.db:
            for i in range(161):
                self.v.experience('test',f'Attempt {i} failed', 'observed failure',60+i)
        self.assertEqual(self.v.stats()['active'],165)
        self.assertTrue(self.v.search('#'+str(a)))

    def test_no_raw_phone_or_conversation_ingestion(self):
        with self.db:
            self.v.apply(dict(action='phone',input=dict(text='Do not copy me'),text='Private message',
                              android={'nodes':['Private screen']}),1)
        self.assertFalse(self.v.search())
        self.act('save',title='Intentional note',body='A label named password is visible')
        self.assertEqual(self.v.stats()['active'],1)

    def test_fts_literals_and_portable_fallback(self):
        self.act('save',title='Botanical garden',body='Sketch orchids')
        self.act('save',title='Library',body='Borrow a novel')
        modes=[False,True] if self.v.fts else [False]
        for enabled in modes:
            with patch.object(self.v,'fts',enabled):
                self.assertEqual(self.v.search('orchid')[0]['id'],1)
                self.assertFalse(self.v.search('") * - !'))
                self.assertEqual(self.v.stats()['active'],2)
        with patch.object(self.v,'fts',False):
            self.assertEqual(self.v.export(),3)

    def test_export_protects_foreign_files_and_does_not_follow_links(self):
        self.act('save',title='../outside',body='An ordinary fact')
        target=self.path.parent/'outside'
        target.write_text('Unrelated')
        self.v.root.mkdir(mode=0o700)
        note=self.v.root/'Note-000001.md'
        note.symlink_to(target)
        self.v.export()
        self.assertTrue(note.is_symlink())
        self.assertEqual(target.read_text(),'Unrelated')
        self.assertTrue(self.v.stats()['error'])
        note.unlink()
        self.assertEqual(self.v.export(),1)
        self.assertTrue(self.v.stats()['exported'])
        note.write_text('Edited by owner')
        self.act('revise',id=1,body='An updated fact')
        self.v.export()
        self.assertEqual(note.read_text(),'Edited by owner')
        self.assertEqual(self.v.stats()['pending'],1)

    def test_memory_database_writes_no_files_and_stale_transaction_replays(self):
        with sqlite3.connect(':memory:') as db:
            v=Vault(db,':memory:')
            v.apply({'remember':'Practice accordion'},0)
            self.assertIsNone(v.root)
            self.assertEqual(v.export(),0)
        db.close()
        self.act('save',title='Music',body='Practice accordion')
        self.db.close()
        self.open()
        self.assertEqual(self.v.export(),2)
        self.assertIn('Practice accordion',(self.v.root/'Note-000001.md').read_text())

    def test_world_note_action_persists_once_with_initial_action_id(self):
        from world import World
        path=self.path.with_name('resident.sqlite')
        world=World(path,10)
        self.addCleanup(world.db.close)
        self.assertIn('save',world.observe(10)['available']['memory'])
        with self.assertRaises(ValueError):
            world.begin(dict(action='memory',target='save',
                             note=dict(title='Details',body='')),10)
        self.assertEqual(world.s['turns'],0)
        self.assertIsNone(world.s['activity'])
        uid=world.begin(dict(action='memory',target='save',
                             note=dict(title='Art',kind='goal',body='Learn watercolor')),11)
        world.db.close()
        world=World(path,11.2)
        self.addCleanup(world.db.close)
        world.tick(13)
        self.assertEqual(world.s['lastOutcome'],dict(id=uid,action='memory',ok=True))
        self.assertEqual(world.vault.stats()['active'],1)
        self.assertEqual(world.observe(13)['memories'][0]['note'],'Learn watercolor')
        self.assertNotIn('memories',world.snapshot(13))
        world.begin(dict(action='memory',target='recall',note=dict(query='art')),15)
        world.tick(19)
        self.assertEqual(world.observe(19)['memories'][0]['kind'],'goal')

    def test_verified_phone_progress_links_without_capturing_raw_device_text(self):
        from world import World
        import phone_control
        world=World(':memory:',10)
        self.addCleanup(world.db.close)
        world.s['phoneHeld']=True
        clock='com.android.deskclock'
        screen=dict(package=phone_control.ROOM,apps=[phone_control.ROOM,clock],
                    view='a'*64,nodes=[],device='play')
        world.handset(screen,10)
        uid=world.begin(dict(action='phone',target='open',view=screen['view'],
                             input=dict(package=clock),task=dict(kind='open',package=clock,goal='Open clock')),11)
        self.assertEqual(world.handset(screen,14)['command']['id'],uid)
        world.ack(dict(id=uid,ok=True),15)
        self.assertFalse(world.vault.search('verified'))
        world.handset(dict(screen,package=clock,view='b'*64,
                           nodes=[dict(label='Private appointment',x=300,y=400)]),16)
        self.assertTrue(world.vault.search('verified'))
        self.assertFalse(world.vault.search('appointment'))
        self.assertEqual(world.vault.stats()['linked'],1)
        item=next(n for n in world.vault.search() if n['kind']=='project')
        self.assertEqual(item['backlinks'][0]['title'],'Phone outcome')
