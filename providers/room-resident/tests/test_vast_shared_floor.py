import json,os,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
import vast_compute as vast
from test_vast_compute import FakeClient

class SharedFloor(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.data=Path(self.tmp.name);self.settings=vast.Settings(self.data)
    def lease(self,root,key,label,instance):
        p=self.data/root/key;p.mkdir(parents=True)
        lease=vast.Lease(self.settings,p)
        lease.write(dict(label=label,id=instance,state="active",controllerPid=os.getpid(),monthlyStart=40,spendStart=0,deadline=time.time()+999,rate=.05,creditStart=10,month="2026-12"))
        return lease
    def test_soft_target_and_invoice_outage_no_block(self):
        fake=FakeClient();self.settings.update(monthlySpend=42.,monthlySpendVerifiedAt=123)
        with patch("vast_compute.Client",return_value=fake),patch.object(fake,"month_spend",side_effect=vast.TransientCloudUnavailable("invoice outage")):
            status=self.settings.select("rented")
            self.assertEqual(status["target"],"rented");self.assertEqual(status["monthlySpend"],42)
            self.assertTrue(status["monthlySpendStale"]);self.assertEqual(status["monthlySpendVerifiedAt"],123)
            p=self.data/"mflux-jobs/jobs"/("a"*32);p.mkdir(parents=True)
            lease=vast.Lease(self.settings,p,fake)
            with patch.object(lease,"start_guard"):
                row=lease.create(dict(id="a"*32),dict(networkGB=1,diskGB=20,purpose="fixture"))
            self.assertEqual(row["state"],"active");self.assertTrue(row["monthlySpendStale"])
        self.assertEqual(vast.budget_seconds({"credit":5},0,fake.quote(20),1),vast.budget_seconds({"credit":5},100,fake.quote(20),1))
        estimate=vast.estimated_budget(dict(rate=.05,networkReserve=.1,deadline=1000),dict(at=0,credit=5,monthly=200),10)
        self.assertTrue(estimate["safe"])

    def test_floor_latches_all_registered_independent_leases_and_explicit_retry(self):
        a=self.lease("mflux-training/rented-caption-runs","a"*32,"caption",11)
        b=self.lease("sensenova-decision/runs","b"*32,"decision",12)
        fake=FakeClient();fake.c=1;fake.rows=[dict(id=11,label="caption"),dict(id=12,label="decision")]
        def destroy(i):
            fake.releases.append(i);fake.rows=[r for r in fake.rows if r["id"]!=i];return True
        fake.destroy=destroy
        with patch("vast_compute.Client",return_value=fake):
            fact=vast.stop_all_rentals(self.settings,fake,"balance floor",balance=1)
            self.assertEqual(fact["releaseStatus"],"released");self.assertEqual(set(fake.releases),{11,12})
            self.assertEqual(a.read()["state"],"released");self.assertEqual(b.read()["state"],"released")
            again=vast.stop_all_rentals(self.settings,fake,"later observer",balance=.9)
            self.assertEqual(again["eventId"],fact["eventId"]);self.assertEqual(len(fake.releases),2)
            pending=self.data/"sensenova-decision/runs"/("c"*32);pending.mkdir()
            fake.c=5
            with self.assertRaisesRegex(vast.CloudUnavailable,"latched"):
                vast.Lease(self.settings,pending,fake).create(dict(id="c"*32),dict(purpose="decision",networkGB=1,diskGB=20,independentTarget=True))
            self.assertEqual(self.settings.select("rented")["target"],"rented")
            self.assertIsNone(vast.shared_stop_fact(self.settings))
    def test_invoice_rollover_failure_does_not_stop_healthy_balance(self):
        a=self.lease("sensenova-decision/runs","a"*32,"sense",11)
        row=a.read();row["month"]="2000-01";a.write(row)
        self.settings.update(target="rented",monthlySpend=42.,monthlySpendVerifiedAt=123)
        fake=FakeClient();fake.rows=[dict(id=11,label="sense")];calls=[]
        def balance():
            calls.append(1)
            if len(calls)==1:return dict(credit=5,spent=1,canPay=True)
            self.assertEqual(fake.releases,[]);self.assertTrue(self.settings.read()["monthlySpendStale"])
            self.assertEqual(self.settings.read()["monthlySpendVerifiedAt"],123)
            return dict(credit=1,spent=5,canPay=True)
        with patch("vast_compute.Client",return_value=fake),patch.object(fake,"account",side_effect=balance),patch.object(fake,"month_spend",side_effect=vast.TransientCloudUnavailable("invoice outage")),patch("vast_compute.time.sleep",return_value=None):
            vast.guardian(self.data,a.path,"sense")
        self.assertEqual(len(calls),2);self.assertEqual(fake.releases,[11])
        self.assertEqual(vast.shared_stop_fact(self.settings)["balance"],1)

    def test_pending_release_blocks_explicit_retry_until_settled(self):
        a=self.lease("mflux-training/rented-caption-runs","a"*32,"caption",11)
        b=self.lease("sensenova-decision/runs","b"*32,"decision",12)
        fake=FakeClient();fake.c=1;fake.rows=[dict(id=11,label="caption"),dict(id=12,label="decision")]
        fail=[True]
        def destroy(i):
            if i==12 and fail[0]:return False
            fake.releases.append(i);fake.rows=[r for r in fake.rows if r["id"]!=i];return True
        fake.destroy=destroy
        fact=vast.stop_all_rentals(self.settings,fake,"floor",balance=1)
        self.assertEqual(fact["releaseStatus"],"pending")
        fake.c=10
        with patch("vast_compute.Client",return_value=fake):
            self.assertEqual(self.settings.select("rented")["target"],"local")
            fail[0]=False
            settled=vast.stop_all_rentals(self.settings,fake,"retry release")
            self.assertEqual(settled["eventId"],fact["eventId"]);self.assertEqual(settled["releaseStatus"],"released")
            self.assertEqual(self.settings.select("rented")["target"],"rented")
        self.assertEqual(fake.releases,[11,12])

    def test_exact_offer_session_does_not_rebid(self):
        fake=FakeClient();p=self.data/"sensenova-decision/runs"/("c"*32);p.mkdir(parents=True)
        prof=dict(networkGB=1,diskGB=20,purpose="decision",independentTarget=True,sessionSeconds=300,quotePolicy={"quoteId":4},image="nvidia/cuda:12.8.1-devel-ubuntu24.04")
        lease=vast.Lease(self.settings,p,fake)
        with patch.object(fake,"profile_quotes",return_value=[],create=True):
            with self.assertRaisesRegex(vast.CloudUnavailable,"no substitute"):lease.create(dict(id="c"*32),prof)
        self.assertFalse(fake.calls)
        with patch.object(fake,"profile_quotes",return_value=[fake.quote(20)],create=True),patch.object(lease,"start_guard"):
            row=lease.create(dict(id="c"*32),prof)
        self.assertLessEqual(row["deadline"]-row["created"],300)
        self.assertEqual(fake.calls[0][2]["image"],prof["image"])
    def test_floor_arrives_during_create_put_reconciles_and_releases(self):
        fake=FakeClient();p=self.data/"sensenova-decision/runs"/("d"*32);p.mkdir(parents=True)
        lease=vast.Lease(self.settings,p,fake)
        def request(path,method="GET",data=None):
            self.assertEqual(method,"PUT")
            fake.rows=[dict(id=99,label=data["label"])]
            vast.latch_stop(self.settings,"floor during create",balance=1)
            return dict(new_contract=99)
        with patch.object(fake,"request",side_effect=request),patch.object(lease,"start_guard"):
            with self.assertRaises(vast.CloudUnavailable):lease.create(dict(id="d"*32),dict(purpose="decision",networkGB=1,diskGB=20,independentTarget=True))
        self.assertEqual(lease.read()["id"],99);self.assertEqual(lease.read()["state"],"released")
        self.assertEqual(fake.releases,[99])
    def test_live_cheapest_selected_inside_admission_single_purchase(self):
        import remote_sensenova as remote
        fake=FakeClient();p=self.data/"sensenova-decision/runs"/("e"*32);p.mkdir(parents=True)
        prof=remote.session_profile(None,None,300)
        quote=dict(id=4,gpu_name="GTX 1080",gpu_ram=8192,compute_cap=610,cuda_max_good=13,cpu_ram=8000,disk_space=30,num_gpus=1,direct_port_count=1,rentable=True,rented=False,dph_total=.045,inet_up_cost=.004,inet_down_cost=.004,duration=999999)
        rows=[dict(quote,id=5,dph_total=.07),dict(quote,id=8,dph_total=.01,gpu_ram=4096),dict(quote,id=9,dph_total=.02,compute_cap=500),quote]
        lease=vast.Lease(self.settings,p,fake);events=[]
        def query(disk,policy):
            events.append("search");self.assertIsNone(policy.get("quoteId"));self.assertEqual(policy["selection"],"lowest-rate");return rows
        def request(path,method="GET",data=None):
            events.append("purchase")
            self.assertEqual(path,"v0/asks/4/");self.assertEqual(method,"PUT")
            receipt=lease.read();self.assertEqual(receipt["quoteId"],4);self.assertEqual(receipt["rate"],.045);self.assertEqual(receipt["state"],"creating")
            self.assertEqual(receipt["quoteDetails"]["gpu_ram"],8192)
            return dict(new_contract=99)
        with patch.object(fake,"profile_quotes",side_effect=query,create=True),patch.object(fake,"request",side_effect=request),patch.object(lease,"start_guard"):
            row=lease.create(dict(id="e"*32),prof)
        self.assertEqual(events,["search","purchase"]);self.assertEqual(row["id"],99)
    def test_live_cheapest_never_substitutes_after_definite_or_ambiguous_failure(self):
        import remote_sensenova as remote
        prof=remote.session_profile(None,None,300)
        for idx,error in enumerate((vast.ProviderRejected("no_such_ask",status=404),vast.TransientCloudUnavailable("unknown response"))):
            fake=FakeClient();p=self.data/"sensenova-decision/runs"/str(idx);p.mkdir(parents=True)
            quote=dict(id=4,gpu_name="GTX 1080",gpu_ram=8192,compute_cap=610,cuda_max_good=13,cpu_ram=8000,disk_space=30,num_gpus=1,direct_port_count=1,rentable=True,rented=False,dph_total=.045,inet_up_cost=.004,inet_down_cost=.004,duration=999999)
            lease=vast.Lease(self.settings,p,fake)
            with patch.object(fake,"profile_quotes",return_value=[quote,dict(quote,id=5,dph_total=.06)],create=True) as query,patch.object(fake,"request",side_effect=error) as request,patch.object(lease,"start_guard"):
                with self.assertRaises(vast.CloudUnavailable):lease.create(dict(id=str(idx)),prof)
            query.assert_called_once();request.assert_called_once()
            self.assertEqual(lease.read()["quoteId"],4)
            lease.write(dict(lease.read(),state="released"))
    def test_profile_query_uses_supported_compute_floor_and_no_id_filter(self):
        import remote_sensenova as remote
        client=vast.Client(self.settings)
        quote=dict(id=4,gpu_name="GTX 1080",gpu_ram=8192,compute_cap=610,cuda_max_good=13,cpu_ram=8000,disk_space=30,num_gpus=1,direct_port_count=1,rentable=True,rented=False,dph_total=.045,duration=999999)
        with patch.object(client,"request",return_value={"offers":[dict(quote,id=5,dph_total=.09),dict(quote,id=6,dph_total=.01,cuda_max_good=11),quote]}) as request:
            rows=client.profile_quotes(20,remote.offer_policy())
        self.assertEqual([r["id"] for r in rows],[4,5]);self.assertEqual(request.call_args.args[2]["compute_cap"],{"gte":610});self.assertNotIn("id",request.call_args.args[2])

    def test_optional_dedicated_gpu_name_policy_does_not_match_unified_memory(self):
        client=vast.Client(self.settings)
        quote=dict(id=4,gpu_name="RTX PRO 6000 Max-Q",gpu_ram=97887,compute_cap=1200,cuda_max_good=13,cpu_ram=32000,disk_space=40,num_gpus=1,direct_port_count=1,rentable=True,rented=False,dph_total=.45,duration=999999)
        unified=dict(quote,id=9,gpu_name="GB10",gpu_ram=121856,dph_total=.1)
        policy=dict(selection="lowest-rate",minGpuRam=95000,minCuda=13,minCpuRam=16000,minComputeCap=1200,gpuNames=["RTX PRO 6000 Max-Q","RTX PRO 6000 WS"])
        with patch.object(client,"request",return_value={"offers":[unified,quote]}) as request:
            rows=client.profile_quotes(20,policy)
        self.assertEqual([r["id"] for r in rows],[4]);self.assertEqual(request.call_args.args[2]["gpu_name"],{"in":policy["gpuNames"]})
        self.assertFalse(vast.compatible_quote(unified,policy,20))
        policy.pop("gpuNames")
        with patch.object(client,"request",return_value={"offers":[unified,quote]}) as request:
            self.assertEqual([r["id"] for r in client.profile_quotes(20,policy)],[9,4])
        self.assertNotIn("gpu_name",request.call_args.args[2])

if __name__=="__main__":unittest.main()
