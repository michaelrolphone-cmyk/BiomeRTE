import pathlib,tempfile,unittest
import resident_experience as history
from world import World

class Recovery(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory()
  self.path=pathlib.Path(self.tmp.name)/'room.sqlite'
  self.w=World(self.path,10,portrait=True);self.w.autonomous_resident=True;self.w.s['phoneHeld']=True
  self.ui=dict(package='org.example.reader',device='play',apps=['org.example.reader'],internet=True,view='a'*64,
      bridgeInstance='bridge-one',lastOperation=None,activeOperation=None,
      nodes=[dict(label='Send',clickable=True,x=200,y=300,bounds=[100,200,300,400])])
  self.w.device.attach('first');self.w.handset(self.ui,11)
 def tearDown(self):
  self.w.db.close();self.tmp.cleanup()
 def choose(self,now=12,observed=None):
  return self.w.begin(dict(action='phone',target='tap',input=dict(x=200,y=300),view=self.ui['view']),now,resident=True,observed_android=observed)
 def recover(self,now=300,**changes):
  self.w.device.attach('second')
  return self.w.handset(dict(self.ui,**changes),now)['command']
 def results(self,op):
  return [e for e in history.review(self.w.db,0,100000)['events'] if e.get('operation')==op and e['kind']=='action result']
 def test_held_native_input_keeps_idle_physical_owner(self):
   import physical_state
   self.w.s["silk"]=True;physical_state.discontinuity(self.w.s)
   revision=self.w.s["roomRevision"];epoch=self.w.s["physicalEpoch"];clock=self.w.s["clock"]
   self.assertIsNone(self.w.s["activity"])
   op=self.choose()
   self.assertIsNone(self.w.s["activity"])
   a=self.w.s["residentPendingAndroid"]
   self.assertEqual(a["id"],op);self.assertTrue(a["independentAndroid"]);self.assertFalse(a.get("physicalOrigin"))
   self.assertEqual(self.w.s["roomRevision"],revision);self.assertEqual(self.w.s["physicalEpoch"],epoch)
   self.assertEqual(self.w.s["clock"],clock)
   self.assertEqual(self.w.handset(self.ui,13)["command"]["id"],op)
   self.w.ack(dict(id=op,ok=True),13.1)
   self.assertIsNone(self.w.s["activity"]);self.assertEqual(self.w.s["roomRevision"],revision)
 def test_before_dispatch_waits_and_receipt_finishes_independently(self):
  op=self.choose()
  self.w.handset_disconnected('first',12.1)
  self.w.tick(250)
  self.assertEqual(self.w.s['residentPendingAndroid']['id'],op)
  self.assertEqual(self.results(op),[])
  body=self.w.begin(dict(action='wait',seconds=30),251,resident=True)
  self.assertEqual(self.recover(252)['id'],op)
  self.assertEqual(self.w.s['activity']['id'],body)
  receipt=dict(id=op,ok=True)
  self.w.ack(receipt,252.1);self.w.ack(receipt,252.2)
  self.assertEqual(self.w.s['activity']['id'],body)
  self.assertEqual(len(self.results(op)),1)
  self.assertIsNone(self.w.s.get('residentPendingAndroid'))
  self.assertIsNone(self.w.handset(dict(self.ui,lastOperation=op,afterReceipt=op),252.3)['command'])
 def test_lost_command_response_replays_same_id_only(self):
  op=self.choose();self.assertEqual(self.w.handset(self.ui,13)['command']['id'],op)
  self.w.handset_disconnected('first',14)
  self.assertEqual(self.recover()['id'],op)
  self.w.ack(dict(id=op,ok=True),301)
  self.assertEqual(len(self.results(op)),1)
 def test_pending_received_receipt_reconciles_without_resend(self):
  op=self.choose();self.w.handset(self.ui,13)
  self.w.handset_disconnected('first',14)
  self.w.device.attach('second')
  self.w.ack(dict(id=op,ok=True),300)
  self.assertIsNone(self.w.handset(dict(self.ui,lastOperation=op,afterReceipt=op),301)['command'])
  self.assertEqual(len(self.results(op)),1)
 def test_active_operation_waits_then_receipt(self):
  op=self.choose();self.w.handset(self.ui,13)
  self.w.handset_disconnected('first',14)
  self.assertIsNone(self.recover(lastOperation=op,activeOperation=op))
  self.assertEqual(self.results(op),[])
  self.w.ack(dict(id=op,ok=True),301)
  self.assertEqual(len(self.results(op)),1)
 def test_new_process_cannot_prove_unsent(self):
  op=self.choose();self.w.handset(self.ui,13)
  self.w.handset_disconnected('first',14)
  self.assertIsNone(self.recover(bridgeInstance='bridge-two'))
  self.assertEqual(self.results(op)[0]['confidence'],'unknown')
  self.assertEqual(len(self.results(op)),1)
 def test_changed_target_not_replayed(self):
  op=self.choose();self.w.handset_disconnected('first',12.1)
  self.assertIsNone(self.recover(view='b'*64,nodes=[dict(label='Delete',clickable=True,x=200,y=300,bounds=[100,200,300,400])]))
  self.assertEqual(self.results(op)[0]['confidence'],'not executed')
 def test_action_selected_during_outage_keeps_original_observation(self):
  before=self.w.device.current(11)
  self.w.handset_disconnected('first',12)
  op=self.choose(200,observed=before)
  self.assertEqual(self.w.s['residentPendingAndroid']['id'],op)
  self.assertEqual(self.recover()['id'],op)
 def test_proven_preinput_transport_failure_does_not_finish(self):
  op=self.choose();self.w.handset(self.ui,13)
  self.w.ack(dict(id=op,ok=False,inputStarted=False,retryableBeforeInput=True),14)
  self.assertEqual(self.results(op),[])
  self.assertEqual(self.w.handset(self.ui,300)['command']['id'],op)
  self.w.ack(dict(id=op,ok=True),301)
  self.assertEqual(len(self.results(op)),1)
 def test_uncertain_transport_receipt_waits_for_recovered_screen(self):
  op=self.choose();self.w.handset(self.ui,13)
  receipt=dict(id=op,ok=False,inputStarted=True,uncertain=True,transportInterrupted=True)
  self.w.ack(receipt,14);self.w.ack(receipt,15)
  self.assertEqual(self.results(op),[])
  self.assertEqual(self.w.s['residentPendingAndroid']['id'],op)
  self.assertIsNone(self.w.handset(dict(self.ui,lastOperation=op,afterReceipt=op),300)['command'])
  self.assertEqual(len(self.results(op)),1)
  self.assertEqual(self.results(op)[0]['confidence'],'unknown')
 def test_pending_id_survives_world_restart(self):
  op=self.choose();self.w.handset_disconnected('first',12.1)
  self.w.db.close()
  self.w=World(self.path,250,portrait=True);self.w.autonomous_resident=True
  self.assertEqual(self.recover()['id'],op)

if __name__=='__main__':unittest.main()
