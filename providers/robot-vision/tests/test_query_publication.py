import json
import pathlib
import sys
import tempfile
import threading
import unittest

sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
from query_publication import QueryPublications


class LookupFault(RuntimeError):
    status = 404


class Authority:
    def __init__(self, rows):
        self.rows, self.calls, self.serial = rows, [], 0
        self.lose_ack = False
        self.fail_before = False

    def call(self, operation, args, rid=None):
        self.calls.append((operation,args,rid))
        if operation == 'cap.registrations':
            return {'registrations':[dict(contract=n,**self.rows.get(n,{'status':'missing'})) for n in args['contracts']]}
        if operation == 'cap.withdraw':
            for n,rev in args['registrations'].items():
                row=self.rows[n]
                if row['registration']!=rev:
                    raise AssertionError('unexpected stale fixture')
                row.update(state='offline',withdrawn_from=rev,registration='retired-'+str(rev))
            return {'withdrawn':list(args['registrations']),'superseded':[]}
        if operation == 'cap.define':
            return {}
        if operation == 'cap.offer':
            n=args['contract']
            if args.get('expected_absent') and n in self.rows:
                raise RuntimeError('concurrent create')
            if 'expected_registration' in args and (self.rows[n].get('registration') or '') != args['expected_registration']:
                raise RuntimeError('later owner')
            self.serial+=1
            self.rows[n]=dict(status='found',registration=str(self.serial),state=args['state'],published_by=args['publication_id'])
            return dict(contract=n,**self.rows[n])
        if self.fail_before:
            self.fail_before=False
            raise TimeoutError('no response')
        result=[]
        for e in args['offers']:
            n=e['offer']['contract'];row=self.rows[n]
            if e['expected_registration']!=row['registration']:
                result.append(dict(contract=n,status='superseded'));continue
            if row['state']==e['offer']['state']:
                result.append(dict(contract=n,state=row['state'],status='unchanged',registration=row['registration']));continue
            self.serial+=1
            row.update(registration=str(self.serial),published_by=args['publication_id'],state=e['offer']['state'])
            result.append(dict(contract=n,status='published',state=row['state'],registration=row['registration']))
        if self.lose_ack:
            self.lose_ack=False
            raise TimeoutError('response lost after durable completion')
        return {'offers':result}


class BulkQueries(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.cfg=dict(state=temp.name,provider='camera',resource='rover',service='robot-vision')
        self.stop=threading.Event()
        self.defs={f'q{i}:1':dict(name=f'q{i}',version=1,inputs={},outputs={}) for i in range(47)}
        self.revs={n:'old-'+n for n in self.defs}
        self.states=dict.fromkeys(self.defs,'ready')
        self.advertised={}
        self.remote=Authority({n:dict(status='found',registration='offline-'+n,state='offline',withdrawn_from=r)
                               for n,r in self.revs.items()})
        self.p=self.publisher()

    def publisher(self):
        def offer(cfg,name,state):return dict(provider=cfg['provider'],resource='rover',service='robot-vision',
                                               contract=name,state=state,capacity=4,usage={'after':'check result'})
        return QueryPublications(self.remote,self.cfg,self.defs,offer,lambda path,v:path.write_text(json.dumps(v)),str)

    def remember(self,name,state,revision):
        self.advertised[name]=state
        if revision:self.revs[name]=revision

    def update(self,publisher=None):
        return (publisher or self.p).reconcile(self.states,self.revs,self.advertised,self.remember,self.stop,
                                               lambda revs:None)

    def test_47_known_offline_queries_restore_in_three_pages_and_warm_ticks_do_no_registry_io(self):
        self.assertFalse(self.update())
        self.assertEqual(self.states,self.advertised)
        self.assertEqual([c[0] for c in self.remote.calls],['cap.registrations','cap.publish']*3)
        pages=[args for op,args,_ in self.remote.calls if op=='cap.publish']
        self.assertEqual([len(p['offers']) for p in pages],[16,16,15])
        self.assertEqual({e['offer']['contract'] for p in pages for e in p['offers']},set(self.states))
        self.assertTrue(all(e['definition']==self.defs[e['offer']['contract']] and
                            e['offer']['usage']=={'after':'check result'} for p in pages for e in p['offers']))
        self.remote.calls.clear()
        self.assertFalse(self.update())
        self.assertEqual(self.remote.calls,[])

    def test_lost_success_reconciles_origin_after_reboot_even_if_native_health_changed(self):
        self.states=dict(list(self.states.items())[:3]);self.remote.lose_ack=True
        self.assertTrue(self.update())
        self.assertEqual(len(list(self.p.directory.glob('*.json'))),1)
        first=next(iter(self.states));self.states[first]='offline'
        self.update(self.publisher())
        self.assertEqual(self.remote.rows[first]['state'],'offline')
        self.assertEqual(self.states,self.advertised)
        self.assertFalse(list(self.p.directory.glob('*.json')))
        self.assertEqual(len([c for c in self.remote.calls if c[0]=='cap.publish']),1)
        self.assertEqual(len([c for c in self.remote.calls if c[0]=='cap.withdraw']),1)

    def test_superseded_and_preexisting_warm_rows_are_not_claimed_or_replaced(self):
        a,b,c=list(self.states)[:3];self.states={a:'ready',b:'ready',c:'ready'}
        self.remote.rows[a]=dict(status='found',registration='successor',state='ready')
        self.revs[b]=None;self.remote.rows[b]=dict(status='found',registration='independent',state='ready')
        self.remote.rows[c]={'status':'superseded'}
        self.update()
        self.assertEqual([e['offer']['contract'] for op,args,_ in self.remote.calls if op=='cap.publish'
                          for e in args['offers']],[])
        self.assertEqual(self.remote.rows[a]['registration'],'successor')
        self.assertIsNone(self.revs[b])
        self.assertEqual(self.advertised,{a:'ready',b:'ready'})

    def test_live_provider_restores_from_an_older_offline_controller_checkpoint(self):
        healthy, absent = list(self.states)[:2]
        self.states = {healthy: "ready", absent: "offline"}
        for name in self.states:
            self.revs[name] = "newer-local-revision"
            self.remote.rows[name] = dict(status="found", registration="checkpoint-revision",
                                          state="offline", withdrawn_from="older-publication")
        self.update()
        self.assertEqual(self.advertised, self.states)
        self.assertEqual(self.remote.rows[healthy]["state"], "ready")
        self.assertEqual(self.remote.rows[absent]["registration"], "checkpoint-revision")
        entries = [entry for op, args, _ in self.remote.calls if op == "cap.publish"
                   for entry in args["offers"]]
        self.assertEqual([(e["offer"]["contract"], e["expected_registration"]) for e in entries],
                         [(healthy, "checkpoint-revision")])

    def test_running_provider_recovers_rolled_back_withdrawal_without_changing_successor_or_deleted_offer(self):
        self.assertFalse(self.update())
        names = sorted(self.states)
        deleted, successor, rolled_back = names[0], names[1], names[-1]
        del self.remote.rows[deleted]
        self.remote.rows[successor]["registration"] = "new-owner"
        self.remote.rows[rolled_back].update(state="offline", registration="old-withdrawal")
        self.remote.calls.clear()
        for _ in range(3):
            self.p.verify_after = 0
            self.assertFalse(self.update())
        scans = [args["contracts"] for op, args, _ in self.remote.calls if op == "cap.registrations"]
        self.assertEqual([len(page) for page in scans], [16, 16, 15])
        self.assertNotIn(deleted, self.remote.rows)
        self.assertEqual(self.remote.rows[successor]["registration"], "new-owner")
        self.assertEqual(self.remote.rows[rolled_back]["state"], "ready")
        writes = [entry for op, args, _ in self.remote.calls if op == "cap.publish" for entry in args["offers"]]
        self.assertEqual([(entry["offer"]["contract"], entry["expected_registration"]) for entry in writes],
                         [(rolled_back, "old-withdrawal")])

    def test_descriptor_rollback_recovers_only_this_installations_publication(self):
        descriptor = "robot.descriptor:1"
        self.defs[descriptor] = dict(name="robot.descriptor", version=1, inputs={}, outputs={})
        self.states = {descriptor: "ready"}
        self.assertFalse(self.update())
        original = self.remote.rows[descriptor].copy()
        self.assertEqual(original["state"], "ready")

        # A subsequent publication is remembered locally, but the authority
        # restores the earlier row. A restarted publisher uses the on-disk key.
        self.revs[descriptor] = "newer-local-revision"
        restarted = self.publisher()
        restarted.verify_after = 0
        self.remote.calls.clear()
        self.assertFalse(self.update(restarted))
        writes = [args for op, args, _ in self.remote.calls if op == "cap.publish"]
        self.assertEqual(len(writes), 1)
        self.assertEqual(writes[0]["offers"][0]["expected_registration"], original["registration"])
        self.assertEqual(self.revs[descriptor], original["registration"])

        # A second publisher using the same authority and resource has its own
        # installation key. Its ready row stays in control across refreshes.
        with tempfile.TemporaryDirectory() as other_state:
            self.cfg["state"] = other_state
            successor = self.publisher()
            successor.directory.mkdir(parents=True)
            successor_id = successor.publication_id([{"offer": {"contract": descriptor}}])
        for proof in (successor_id, original["published_by"][:-1] + "x", "vision-query-legacy"):
            self.remote.rows[descriptor].update(registration="successor", published_by=proof)
            self.advertised.clear()
            self.remote.calls.clear()
            self.assertFalse(self.update(restarted))
            self.assertFalse(any(op in ("cap.offer", "cap.publish") for op, _, _ in self.remote.calls))
            self.assertEqual(self.remote.rows[descriptor]["registration"], "successor")

    def test_persisted_offline_descriptor_replayed_after_recovery_keeps_ownership(self):
        name = "robot.descriptor:1"
        self.defs[name] = dict(name="robot.descriptor", version=1, inputs={}, outputs={})
        self.p.directory.mkdir(parents=True)
        plan_id = "vision-query-legacy"
        entry = self.p.make_entry(name, "offline", None)
        plan = dict(id=plan_id, absent=[name],
                    arguments=dict(self.p.scope, offers=[entry], publication_id=plan_id))
        path = self.p.directory / (plan_id + ".json")
        path.write_text(json.dumps(plan))
        self.states = {name: "ready"}
        self.assertFalse(self.update())
        row = self.remote.rows[name]
        self.assertEqual(row["state"], "ready")
        restarted = self.publisher()
        self.assertTrue(restarted.own_descriptor(name, row))
        self.assertEqual(restarted.changed_publication_id(name, plan_id), row["published_by"])

    def test_stop_fences_a_pending_restore_even_if_the_old_offline_row_is_still_visible(self):
        self.states=dict(list(self.states.items())[:2]);self.remote.fail_before=True
        self.assertTrue(self.update())
        retired=[]
        self.p.stop(self.remember,retired.append)
        self.assertEqual(retired,[{n:'offline-'+n for n in self.states}])
        self.assertFalse(list(self.p.directory.glob('*.json')))

    def test_one_invalid_first_enrollment_does_not_block_known_or_new_healthy_contracts(self):
        broken, new, recovered = sorted(self.states)[:3]
        self.states = dict.fromkeys((broken, new, recovered), 'ready')
        del self.remote.rows[broken], self.remote.rows[new]
        original = self.remote.call
        def reject_broken_definition(name, args, rid=None):
            if name == 'cap.define' and args['name'] == self.defs[broken]['name']:
                raise ValueError('Invalid contract definition')
            return original(name, args, rid)
        self.remote.call = reject_broken_definition

        for attempt in range(2):
            self.assertTrue(self.update())
            self.assertEqual(self.advertised, {new: 'ready', recovered: 'ready'})
            self.assertEqual(self.p.pending_names(), {broken})
        self.assertEqual(sum(op == 'cap.publish' for op, _, _ in self.remote.calls), 1)
        self.assertEqual(sum(op == 'cap.offer' for op, _, _ in self.remote.calls), 1)

    def test_new_unenrolled_contract_does_not_block_enrolled_siblings(self):
        first, denied, last = sorted(self.states)[:3]
        self.states = dict.fromkeys((first, denied, last), 'ready')
        original = self.remote.call
        denied_requests = []
        class ScopeDenied(RuntimeError):
            status = 403
        def scoped(operation, args, rid=None):
            if operation == 'cap.registrations' and denied in args['contracts']:
                denied_requests.append(args['contracts'])
                raise ScopeDenied('Offer or resource outside provider grant')
            return original(operation, args, rid)
        self.remote.call = scoped
        self.assertFalse(self.update())
        self.assertEqual(self.advertised, {first:'ready', last:'ready'})
        self.assertEqual(self.remote.rows[denied]['state'], 'offline')
        requests = len(denied_requests)
        self.assertFalse(self.update())
        self.assertEqual(len(denied_requests), requests)
        self.remote.call = original
        self.p.denied_until[denied] = 0
        self.assertFalse(self.update())
        self.assertEqual(self.advertised, self.states)
        self.assertNotIn(denied, self.p.denied_until)

    def test_explicit_legacy_protocol_falls_back_once(self):
        original=self.remote.call
        def old(name,args,rid=None):
            if name=='cap.registrations':
                raise LookupFault('Unknown operation')
            return original(name,args,rid)
        self.remote.call=old
        self.assertIsNone(self.update())
        self.assertTrue(self.p.legacy)
