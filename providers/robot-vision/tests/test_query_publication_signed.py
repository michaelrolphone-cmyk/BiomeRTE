"""The enrolled native registration protocol against the actual signed controller."""
import copy
import pathlib
import sys
import tempfile
import threading
import unittest

sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
import biome_provider as adapter
from query_publication import QueryPublications
from biomerte.app import Application, initialize
from biomerte.identity import fingerprint, generate, sign
from biomerte.store import uid


class SignedQueryPublication(unittest.TestCase):
    def test_47_real_vision_schemas_and_offers_recover_in_six_signed_calls(self):
        with tempfile.TemporaryDirectory() as folder:
            root=pathlib.Path(folder)
            state=root/'state';state.mkdir()
            home=root/'authority';initialize(str(home),'qualification')
            app=Application(str(home))
            private=str(root/'provider.key')
            public=generate(private);actor=fingerprint(public)
            definitions=dict(list(adapter.CONTRACTS.items())[:47])
            self.assertEqual(len(definitions),47)
            cfg=dict(state=str(state),provider=actor,resource='vision',site='qualification',slots=4)
            permissions=['cap.define','cap.offer','resource:vision',*('offer:'+name for name in definitions)]
            app.call('peer.trust',dict(public_key=public,label='publisher',scopes=permissions),uid())
            old={}
            for name,spec in definitions.items():
                app.call('cap.define',spec,uid())
                old[name]=app.call('cap.offer',adapter.offer(cfg,name,'ready'),uid())['registration']
            app.call('cap.withdraw',dict(provider=actor,resource='vision',service='robot-vision',registrations=old),uid())
            calls=[]
            class Remote:
                def call(self,name,args,rid=None):
                    rid=rid or uid()
                    calls.append(name)
                    body=dict(site=cfg['site'],realm='site',operation=name,arguments=args,id=rid)
                    return app.call(name,args,rid,auth=dict(actor=actor,signature=sign(private,body)))
            worker=QueryPublications(Remote(),cfg,definitions,adapter.offer,adapter.write_registry_json,adapter.retry_diagnostic)
            local_revisions=old.copy()
            states=dict.fromkeys(definitions,'ready');observed={}
            def remember(name,state,revision):
                observed[name]=state
                if revision is not None:
                    local_revisions[name]=revision
            def stop_unused(revisions):self.fail('No ambiguous retirement in fixture')
            for _ in range(2):
                self.assertFalse(worker.reconcile(states,local_revisions,observed,remember,threading.Event(),stop_unused))
            self.assertEqual(calls,['cap.registrations','cap.publish']*3)
            self.assertEqual(observed,states)
            self.assertTrue(all(local_revisions[n]!=old[n] for n in states))
            confirmed={v['contract']:v for v in app.call('cap.discover',{},uid())['offers'] if v['provider']==actor}
            for name in definitions:
                self.assertEqual((confirmed[name]['state'],confirmed[name]['registration']),('ready',local_revisions[name]))
                self.assertEqual(confirmed[name]['capacity'], cfg['slots'] + 1)

    def test_descriptor_timestamp_refreshes_on_signed_authority_after_checkpoint_rollback(self):
        from biomerte.store import digest
        with tempfile.TemporaryDirectory() as folder:
            root = pathlib.Path(folder)
            home = root / "authority"
            initialize(str(home), "qualification")
            app = Application(str(home))
            key = str(root / "provider.key")
            public = generate(key)
            actor = fingerprint(public)
            name = "robot.descriptor:1"
            scope = dict(provider=actor, resource="spider", service="robot-vision")
            cfg = dict(scope, site="qualification", state=str(root / "state"), slots=4,
                       robot_id="spider", robot_descriptor={"observed_at": 1})
            permissions = ["cap.define", "cap.offer", "resource:spider", "offer:" + name]
            app.call("peer.trust", dict(public_key=public, label="publisher", scopes=permissions), uid())

            calls = []
            class Remote:
                legacy = False
                lose_ack = False

                def call(self, operation, args, rid=None):
                    rid = rid or uid()
                    body = dict(site=cfg["site"], realm="site", operation=operation, arguments=args, id=rid)
                    reply = app.call(operation, args, rid, auth=dict(actor=actor, signature=sign(key, body)))
                    calls.append((operation, copy.deepcopy(args), rid, copy.deepcopy(reply)))
                    if self.legacy and operation == "cap.registrations":
                        for row in reply["registrations"]:
                            row.pop("can_refresh_descriptor", None)
                    if self.lose_ack and operation == "cap.publish":
                        self.lose_ack = False
                        raise TimeoutError("Lost receipt after commit")
                    return reply

            remote = Remote()
            def publisher():
                return QueryPublications(remote, cfg, adapter.CONTRACTS, adapter.offer,
                                         adapter.write_registry_json, adapter.retry_diagnostic)

            revisions, advertised = {}, {}
            def remember(contract, state, revision):
                advertised[contract] = state
                if revision:
                    revisions[contract] = revision

            def refresh(worker, observed_at):
                cfg["robot_descriptor"]["observed_at"] = observed_at
                advertised.clear()
                calls.clear()
                return worker.reconcile({name: "ready"}, revisions, advertised, remember,
                                        threading.Event(), self.fail)

            worker = publisher()
            self.assertFalse(refresh(worker, 1))
            self.assertEqual([c[0] for c in calls], ["cap.registrations", "cap.define", "cap.offer"])
            offer_id = digest([actor, name, "spider"])
            kinds = ("offers", "_offer_provenance")
            store = app.stores["site"]
            checkpoint = store.execute(lambda tx: {k: tx.get(k, offer_id) for k in kinds}, read_only=True)
            self.assertFalse(refresh(worker, 2))
            self.assertEqual([c[0] for c in calls], ["cap.registrations", "cap.publish"])
            historical = calls[-1]
            self.assertTrue(historical[1]["refresh_descriptor"])
            self.assertNotEqual(revisions[name], checkpoint["offers"]["registration"])
            store.execute(lambda tx: [tx.put(k, offer_id, checkpoint[k]) for k in kinds])

            self.assertFalse(refresh(publisher(), 3))
            self.assertEqual([c[0] for c in calls], ["cap.registrations", "cap.publish"])
            current = store.execute(lambda tx: tx.need("offers", offer_id), read_only=True)
            self.assertEqual(current["registration"], revisions[name])
            self.assertEqual(current["configuration"]["robot_descriptor"]["observed_at"], 3)

            # The original reply remains replayable across newer revisions.
            op, args, rid, old_reply = historical
            self.assertEqual(remote.call(op, args, rid), old_reply)
            self.assertEqual(remote.call(op, args, uid())["offers"][0]["status"], "superseded")

            remote.legacy = True
            self.assertFalse(refresh(worker, 4))
            self.assertEqual([c[0] for c in calls],
                             ["cap.registrations", "cap.publish", "cap.define", "cap.offer"])
            legacy_op, legacy_args, legacy_id, legacy_reply = calls[1]
            self.assertNotIn("refresh_descriptor", legacy_args)
            self.assertEqual(legacy_reply["offers"][0]["status"], "different")

            remote.legacy = False
            remote.lose_ack = True
            self.assertTrue(refresh(worker, 5))
            self.assertEqual([c[0] for c in calls], ["cap.registrations", "cap.publish"])
            committed = calls[-1][3]["offers"][0]["registration"]
            remote.legacy = True  # Restart on an authority with the previous protocol.
            self.assertFalse(refresh(publisher(), 5))
            self.assertEqual([c[0] for c in calls], ["cap.registrations"])
            self.assertEqual(revisions[name], committed)
            self.assertEqual(remote.call(legacy_op, legacy_args, legacy_id), legacy_reply)

            # A concurrent publisher's ready revision cannot be taken over, even
            # if its descriptor timestamp differs and the installation remembers an older one.
            competitor = app.call("cap.offer", dict(adapter.offer(cfg, name, "ready"),
                                  publication_id="another-installation", expected_registration=committed), uid())
            remote.legacy = False
            self.assertFalse(refresh(publisher(), 6))
            self.assertEqual([c[0] for c in calls], ["cap.registrations"])
            latest = store.execute(lambda tx: tx.need("offers", offer_id), read_only=True)
            self.assertEqual(latest["registration"], competitor["registration"])
            self.assertEqual(latest["configuration"]["robot_descriptor"]["observed_at"], 5)
