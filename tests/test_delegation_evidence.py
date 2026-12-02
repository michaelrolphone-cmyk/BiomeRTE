import os
import secrets
import tempfile
import time
import unittest

from biomerte.api import Context, command
from biomerte.app import Application, initialize
from biomerte.delegation_evidence import EXPIRED, WINDOW
from biomerte.identity import generate, sign, verify
from biomerte.store import Fault


class DelegationEvidence(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        initialize(tmp.name)
        self.path = tmp.name
        self.app = Application(tmp.name)
        self.store = self.app.stores['site']
        self.actor = Context(self.app)
        self.actor.authenticated_actor = 'peer-owned'
        self.calls = 0
        self.plan = [dict(resource=r, task='task-'+r, contract='robot.vision.status:1') for r in ('rover','spider')]
        def seed(tx):
            tx.put('runs','run',{'id':'run','state':'running'})
            tx.put('waits','wait',{'kind':'delegate', 'id':'wait', 'to':'grok', 'run':'run', 'state':'open',
                                  'answer_schema':{'summary':'str'}, 'contact_deadline':time.time()+900,
                                  'context':{'lease_window':self.plan,'correlation':'window'}})
            for entry, generation in zip(self.plan, (1918,344)):
                r = entry['resource']
                tx.put('leases', r, dict(entry, id=r, state='bound', generation=generation, guard=r,
                                         owner='admin', authenticated_owner='peer-owned', offer='offer-'+r))
                tx.put('guards',r,dict(holder=r,generation=generation,resource=r))
        self.store.execute(seed)
        self.claim = {'id':'wait','claimant':'receiver'}
        self.proof = secrets.token_hex(32)
        self.call('delegation.claim',dict(self.claim,claim_proof=self.proof),'original-claim')

    def call(self, op, args, key=None, ctx=None):
        self.calls += 1
        return self.store.execute(lambda tx: command(tx, ctx or self.actor, op, args, key or 'call-'+str(self.calls)))

    def update(self, kind, id, **changes):
        self.store.execute(lambda tx: tx.put(kind,id,dict(tx.need(kind,id), **changes)))

    def expire(self):
        self.update('waits','wait',state='failed',error=EXPIRED,contact_deadline=time.time()-2)
        self.update('runs','run',state='failed',result={'error':EXPIRED})

    def test_bound_window_constructed_from_current_fences_in_same_transaction(self):
        body={'delegation_id':'wait','claimant':'receiver','claim_proof':self.proof,'bound_at':10.0,
              'leases':[{'lease':'rover','generation':1917},{'lease':'spider','generation':343}]}
        args={'to':WINDOW,'correlation':'window','body':body}
        sent=self.call('bus.send',args)
        self.assertTrue(sent['verified_lease_window'])
        self.assertEqual([row['generation'] for row in sent['body']['leases']], [1918,344])
        self.assertGreater(sent['body']['bound_at'], 10.0)
        self.assertNotIn('claim_proof', str(sent))
        for invalid in (dict(args,correlation='wrong'), dict(args,body=dict(body,claimant='other')),
                        dict(args,body=dict(body,leases=['rover','rover'])),
                        dict(args,body=dict(body,claim_proof='guessed'))):
            with self.assertRaises(Fault): self.call('bus.send',invalid)
        self.update('guards','spider',generation=345)
        with self.assertRaises(Fault): self.call('bus.send',args)
        self.update('guards','spider',generation=344)
        self.update('leases','spider',state='held')
        with self.assertRaises(Fault): self.call('bus.send',args)
        self.update('leases','spider',state='bound',authenticated_owner='another-principal')
        with self.assertRaises(Fault): self.call('bus.send',args)
        self.update('leases','spider',authenticated_owner='peer-owned',shared_owner_released=True)
        with self.assertRaises(Fault): self.call('bus.send',args)
        self.assertEqual(len(self.call('bus.inbox',{'address':WINDOW})),1)

    def test_actual_signed_release_is_retained_on_wait_after_receipt_expires(self):
        key = os.path.join(self.path,'work-key.pem')
        pub = generate(key)
        actor = self.app.call('peer.trust',{'public_key':pub,'label':'worker','scopes':['cap.release']},
                              'enroll-release-worker')['id']
        self.app.controller_operator_actors = {actor}
        self.app.controller_actor_aliases = {actor:'admin'}
        self.actor.authenticated_actor = actor
        self.update('waits','wait',claim_actor=actor)
        for robot in ('rover','spider'):
            self.update('leases',robot,authenticated_owner=actor)
        self.call('bus.send',{'to':WINDOW,'correlation':'window','body':{
            'event':'both_bound','delegation_id':'wait','claimant':'receiver','claim_proof':self.proof,
            'leases':['rover','spider']}})
        self.expire()
        args = {'lease':'rover','generation':1918}
        envelope = {'site':self.app.site,'realm':'site','operation':'cap.release','arguments':args,'id':'signed-release'}
        auth = {'actor':actor,'signature':sign(key,envelope)}
        self.app.call('cap.release',args,'signed-release',auth=auth)
        receipt, = self.call('delegation.get',{'id':'wait'})['lease_release_receipts']
        self.assertEqual(receipt['actor'],actor)
        self.assertEqual(receipt['observed_generation'],1918)
        self.assertEqual(receipt['released_generation'],1919)
        self.assertEqual(receipt['signed_request']['envelope'],envelope)
        verify(pub,receipt['signed_request']['signature'],envelope)
        from biomerte.store import digest
        self.store.execute(lambda tx: tx.drop('_receipt',digest(['admin','signed-release'])))
        self.assertEqual(self.call('delegation.get',{'id':'wait'})['lease_release_receipts'],[receipt])
        self.assertEqual(self.call('process.get',{'run':'run'})['state'],'failed')

    def test_exactly_one_late_report_and_immutable_timeout(self):
        self.expire()
        args=dict(self.claim,result={'summary':'released'},claim_proof=self.proof)
        self.assertNotIn('claim_proof',self.call('delegation.get',{'id':'wait'}))
        other=Context(self.app)
        other.authenticated_actor='another-signed-peer'
        with self.assertRaises(Fault): self.call('delegation.complete',args,ctx=other)
        with self.assertRaises(Fault): self.call('delegation.complete',dict(args,claim_proof='bad'))
        with self.assertRaises(Fault): self.call('delegation.complete',dict(args,result={'other':1}))
        first=self.call('delegation.complete',args)
        self.assertEqual(self.call('delegation.complete',args),first)
        self.assertEqual((first['state'], first['run_state']), ('failed', 'failed'))
        self.assertEqual(first['error'],EXPIRED)
        self.assertEqual(first['late_outcome']['reported_result'],{'summary':'released'})
        run=self.call('process.get',{'run':'run'})
        self.assertEqual(run['result'],{'error':EXPIRED})
        self.assertEqual(run['delegation_evidence'],['wait'])
        with self.assertRaises(Fault): self.call('delegation.complete',dict(args,result={'summary':'other'}))
        with self.assertRaises(Fault): self.call('delegation.complete',dict(self.claim,error='failed',claim_proof=self.proof))
        recovered=self.call('delegation.claim',dict(self.claim,claim_proof=self.proof),'original-claim')
        self.assertNotIn('claim_proof', recovered)
        with self.assertRaises(Fault): self.call('delegation.claim',self.claim,'original-claim')

    def test_legacy_claim_requires_original_signed_receipt_and_labels_account(self):
        self.store.execute(lambda tx: tx.put('waits','wait',{k:v for k,v in tx.need('waits','wait').items() if k!='claim_actor'}))
        self.store.execute(lambda tx: tx.drop('_delegation_claim_proofs','wait'))
        self.expire()
        kwargs=dict(self.claim,error='actual outcome')
        with self.assertRaises(Fault): self.call('delegation.complete',kwargs)
        with self.assertRaises(Fault): self.call('delegation.complete',dict(kwargs,claim_request_id='missing'))
        result=self.call('delegation.complete',dict(kwargs,claim_request_id='original-claim'))
        self.assertEqual(result['late_outcome']['attribution'],'original_account_claim_receipt')

    def test_operator_evidence_is_pinned_and_distinct_from_worker_answer(self):
        self.expire()
        rec=self.call('knowledge.put',{'key':'test.grok','type':'delegation_evidence','body':{
            'delegation_id':'wait','run':'run','claimant':'receiver','reported':'release not independently verified'}})
        args={'id':'wait','key':'test.grok','rev':rec['rev']}
        linked=self.call('delegation.link_evidence',args)
        self.assertEqual(linked['evidence_revisions'][0]['rev'],rec['rev'])
        self.assertEqual(self.call('delegation.link_evidence',args),linked)
        self.assertNotIn('late_outcome',linked)
        self.assertEqual(linked['error'],EXPIRED)
        self.assertEqual(self.call('process.get',{'run':'run'})['delegation_evidence'],['wait'])
        with self.assertRaises(Fault): self.call('delegation.link_evidence',dict(args,key='wrong'))
        restricted=Context(self.app,actor='worker',permissions=['delegation.link_evidence'])
        with self.assertRaises(Fault): self.call('delegation.link_evidence',args,ctx=restricted)
