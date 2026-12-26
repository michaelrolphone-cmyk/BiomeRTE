import json,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
import vast_compute as vast
from mflux_jobs import atomic_json
from test_vast_compute import FakeClient

class CohortClient(FakeClient):
    """Neutral provider whose exact confirmed leases can coexist and reconcile."""
    def __init__(self):
        super().__init__();self.next_id=100
    def request(self,path,method="GET",data=None):
        self.calls.append((path,method,data))
        if method=="PUT":
            self.next_id+=1
            self.rows.append(dict(id=self.next_id,label=data["label"],actual_status="running",
                                  ssh_host="fixture",ssh_port=22))
            return dict(new_contract=self.next_id)
        raise AssertionError("Unexpected neutral provider call")
    def destroy(self,i,instance_key=None):
        self.releases.append(i);self.rows=[r for r in self.rows if r["id"]!=i];return True

class NewAdmissionPolicy(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.data=Path(self.tmp.name);self.settings=vast.Settings(self.data);self.settings.update(target="rented")
        self.fake=CohortClient()
    def lease(self,kind,key):
        roots={"train":"mflux-jobs/jobs","decision":"sensenova-decision/runs",
               "video":"Gallery/.mflux-transforms/jobs","caption":"mflux-training/rented-caption-runs"}
        path=self.data/roots[kind]/(key*32);path.mkdir(parents=True)
        return vast.Lease(self.settings,path,self.fake)
    def train(self,lease):
        (lease.path/"dataset").mkdir()
        return lease.create(dict(id=lease.path.name,settings=dict(rank=16,checkpointEvery=1),totalSteps=1))
    def decision(self,lease):
        return lease.create(dict(id=lease.path.name),dict(purpose="decision",networkGB=1,diskGB=45,independentTarget=True))
    def video(self,lease,legacy=None):
        profile=dict(purpose="video",networkGB=1,diskGB=45)
        if legacy is not None:profile["allowConcurrent"]=legacy
        return lease.create(dict(id=lease.path.name),profile)
    def test_training_sensenova_video_coexist_and_only_second_video_waits(self):
        train=self.lease("train","a");sense=self.lease("decision","b")
        first=self.lease("video","c");second=self.lease("video","d");extra=self.lease("caption","e")
        with patch.object(vast.Lease,"start_guard"),patch("vast_compute.run_ssh",return_value=b"armed"):
            a=self.train(train);b=self.decision(sense);c=self.video(first,False)
            self.assertEqual([a["purpose"],b["purpose"],c["purpose"]],["lora","decision","video"])
            self.assertEqual(len(self.fake.rows),3)
            with self.assertRaisesRegex(vast.RentalBusy,"Another video render"):
                self.video(second,True) # old override cannot bypass a real occupied video slot
            self.assertEqual(len(self.fake.calls),3);self.assertIsNone(second.read())
            # Non-video work is still independent while the video slot is occupied.
            e=extra.create(dict(id=extra.path.name),dict(purpose="caption",networkGB=1,diskGB=45,independentTarget=True))
            self.assertEqual(e["purpose"],"caption")
            budget=vast.combined_budget(self.settings,c,dict())
            self.assertAlmostEqual(budget["rate"],4*.47)
            with self.assertRaisesRegex(vast.CloudUnavailable,"Previous rented instance"):
                self.video(first)
            self.assertTrue(first.finish())
            d=self.video(second)
            self.assertEqual(d["purpose"],"video")
            self.assertEqual({x["id"] for x in self.fake.rows},{a["id"],b["id"],d["id"],e["id"]})
    def test_two_simultaneous_video_admissions_send_only_one_purchase(self):
        import threading
        leases=[self.lease("video","a"),self.lease("video","b")]
        gate=threading.Barrier(2);results=[]
        def submit(lease):
            gate.wait()
            try:results.append(self.video(lease)["state"])
            except vast.RentalBusy as error:
                self.assertIn("Another video render",str(error));results.append("waiting")
        with patch.object(vast.Lease,"start_guard"),patch("vast_compute.run_ssh",return_value=b"armed"):
            threads=[threading.Thread(target=submit,args=(l,)) for l in leases]
            for t in threads:t.start()
            for t in threads:t.join(timeout=10)
        self.assertFalse(any(t.is_alive() for t in threads))
        self.assertEqual(sorted(results),["active","waiting"])
        self.assertEqual(len(self.fake.calls),1)
    def test_legacy_video_receipt_and_unresolved_rental_are_safe(self):
        old=self.lease("video","a");new=self.lease("video","b")
        old.write(dict(state="active",label="old-render",id=42,rate=.5,deadline=time.time()+300))
        with self.assertRaisesRegex(vast.RentalBusy,"Another video render"):
            self.video(new)
        self.assertEqual(self.fake.calls,[])
        old.write(dict(state="uncertain",label="old-render",id=None,rate=.5,deadline=time.time()+300))
        sense=self.lease("decision","c")
        with self.assertRaisesRegex(vast.RentalBusy,"confirmed budget receipt"):
            self.decision(sense)
        self.assertEqual(self.fake.calls,[])
    def test_explicit_nonvideo_purpose_is_not_claimed_by_gallery_legacy_path(self):
        receipt=self.lease("video","a").receipt
        self.assertFalse(vast.video_lease(receipt,dict(purpose="photo",label="room-photo-legacy")))
        self.assertFalse(vast.video_lease(receipt,dict(label="room-photo-legacy")))
        self.assertTrue(vast.video_lease(receipt,dict(label="old-render")))
        self.assertTrue(vast.video_lease(receipt,dict(purpose="video",label="new-id")))
    def test_short_video_offer_does_not_shorten_healthy_legacy_peer_cutoff(self):
        train=self.lease("train","a");decision=self.lease("decision","b");video=self.lease("video","c")
        self.fake.c=80
        deadline=time.time()+48*3600
        for peer,id,rate,purpose in ((train,71,.4620555556,"lora"),(decision,72,.0522222222,"decision")):
            label="room-"+purpose+"-fixture"
            peer.write(dict(state="active",label=label,id=id,rate=rate,deadline=deadline,networkReserve=.1))
            self.fake.rows.append(dict(id=id,label=label,actual_status="running",ssh_host="fixture",ssh_port=22))
        short=dict(self.fake.quote(45),duration=600)
        with patch.object(self.fake,"quotes",return_value=[short]),patch.object(vast.Lease,"start_guard"),patch("vast_compute.run_ssh") as ssh:
            result=self.video(video)
        self.assertEqual(result["deadline"]-result["created"],600)
        self.assertEqual([train.read()["deadline"],decision.read()["deadline"]],[deadline,deadline])
        ssh.assert_not_called()
        self.assertAlmostEqual(vast.combined_budget(self.settings,result,{})["rate"],.4620555556+.0522222222+.47)
    def test_provider_expiry_releases_only_video_not_healthy_legacy_peers(self):
        import os,datetime
        train=self.lease("train","a");decision=self.lease("decision","b");video=self.lease("video","c")
        with patch.object(vast.Lease,"start_guard"),patch("vast_compute.run_ssh",return_value=b"armed"):
            a=self.train(train);b=self.decision(decision);c=self.video(video)
        now=time.time();c.update(deadline=now-1,providerDeadline=now-1,controllerPid=os.getpid())
        video.write(c)
        with patch("vast_compute.Client",return_value=self.fake):
            vast.guardian(self.data,video.path,c["label"])
        self.assertEqual(self.fake.releases,[c["id"]])
        self.assertIsNone(vast.shared_stop_fact(self.settings))
        self.assertEqual([train.read()["state"],decision.read()["state"]],["active","active"])
    def test_shared_floor_releases_concurrent_cohort_without_new_purchase(self):
        train=self.lease("train","a");sense=self.lease("decision","b");video=self.lease("video","c")
        another=self.lease("decision","d")
        with patch.object(vast.Lease,"start_guard"),patch("vast_compute.run_ssh",return_value=b"armed"):
            a=self.train(train);b=self.decision(sense);c=self.video(video)
            self.fake.c=1
            with self.assertRaisesRegex(vast.CloudUnavailable,"at or below"):
                self.decision(another)
        self.assertEqual(len(self.fake.calls),3)
        self.assertEqual(set(self.fake.releases),{a["id"],b["id"],c["id"]})
        self.assertEqual([x.read()["state"] for x in (train,sense,video)],["released"]*3)
        self.assertEqual(vast.shared_stop_fact(self.settings)["balance"],1)
        self.assertIsNone(another.read())
if __name__=="__main__":unittest.main()
