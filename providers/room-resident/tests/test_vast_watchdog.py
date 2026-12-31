import json,tempfile,time,unittest
from pathlib import Path
from unittest.mock import MagicMock,patch
import vast_watchdog as watchdog
import vast_compute as vast
from mflux_jobs import atomic_json

class RenewableWatchdog(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.data=Path(self.tmp.name);self.settings=vast.Settings(self.data)
        self.path=self.data/"sensenova-decision/runs"/("a"*32);self.path.mkdir(parents=True)
        self.client=MagicMock();self.lease=vast.Lease(self.settings,self.path,self.client)
        now=time.time()
        row=dict(id=42,label="exact",state="active",deadline=now+1000,financialDeadline=now+1000,rate=.05,networkReserve=.1,retainDisk=True,computeState="running")
        row.update(watchdog.initial_fields(row,{"duration":86400},now));self.lease.write(row)
        atomic_json(self.path/"session.json",dict(instanceId=42,connection=dict(ssh_host="neutral",ssh_port=22)))
        self.inst=dict(id=42,ssh_host="neutral",ssh_port=22)
    def status(self,row):
        return f"ready 42 {row['watchdogGeneration']} {row['watchdogDeadline']} {row['watchdogCeiling']}".encode()
    def test_peer_expiry_not_misclassified_as_financial_cutoff(self):
        quote=dict(duration=60,dph_total=.05,inet_up_cost=0,inet_down_cost=0)
        self.assertEqual(vast.budget_seconds({"credit":10},0,quote,0),60)
        self.assertGreater(vast.financial_seconds({"credit":10},quote,0),60)
        row=self.lease.read()
        self.assertIsNone(vast.lease_expiry_reason(row))
        row["deadline"]=row["providerDeadline"]
        self.assertEqual(vast.lease_expiry_reason(row),"Vast provider contract reached its own expiry")
    def test_live_renew_after_peer_ends_and_preserve_provider_ceiling(self):
        row=self.lease.read()
        commands=[]
        def remote(ssh,cmd):
            commands.append(cmd)
            if "printf 'ready" in cmd:return self.status(self.lease.read())
            pending=self.lease.read()["watchdogPending"];return f"updated {pending['generation']} {pending['deadline']}".encode()
        with patch.object(vast,"run_ssh",side_effect=remote):
            vast.reconcile_renewable_financial_deadline(self.lease,10,time.time())
        out=self.lease.read()
        self.assertGreater(out["deadline"],row["deadline"])
        self.assertLessEqual(out["deadline"],row["providerDeadline"])
        self.assertEqual(out["watchdogDeadline"],int(out["deadline"]))
        self.assertEqual(out["providerDeadline"],row["providerDeadline"])
        self.assertEqual(len(commands),2)
    def test_pending_lost_ack_reconciled_without_duplicate_write(self):
        row=self.lease.read();target=row["deadline"]+200
        def lost(ssh,cmd):
            if "printf 'ready" in cmd:return self.status(row)
            raise vast.CloudUnavailable("lost acknowledgement")
        with patch.object(vast,"run_ssh",side_effect=lost):
            with self.assertRaises(vast.CloudUnavailable):vast.renewable_watchdog_update(self.lease,self.inst,target)
        req=self.lease.read()["watchdogPending"]
        actual=dict(row,watchdogGeneration=req["generation"],watchdogDeadline=req["deadline"])
        with patch.object(vast,"run_ssh",return_value=self.status(actual)) as call:
            out=vast.renewable_watchdog_update(self.lease,self.inst,target)
            call.assert_called_once()
        self.assertEqual(out["watchdogDeadline"],req["deadline"])
        self.assertNotIn("watchdogPending",out)
    def test_stopped_local_forecast_renews_but_remote_installed_deadline_preserved(self):
        row=self.lease.read();row.update(computeState="stopped",storageHourly=.005);self.lease.write(row)
        with patch.object(vast,"run_ssh") as send:
            vast.reconcile_renewable_financial_deadline(self.lease,10,time.time());send.assert_not_called()
        out=self.lease.read();self.assertGreater(out["deadline"],row["deadline"])
        self.assertEqual(out["watchdogDeadline"],row["watchdogDeadline"])
    def test_actual_floor_and_terminal_cannot_renew(self):
        row=self.lease.read()
        with patch.object(vast,"run_ssh",return_value=b"terminal") as send:
            with self.assertRaises(vast.CloudUnavailable):vast.renewable_watchdog_update(self.lease,self.inst,row["deadline"]+100)
            send.assert_called_once()
        vast.latch_stop(self.settings,"floor",balance=1)
        with patch.object(vast,"run_ssh") as send:
            with self.assertRaises(vast.CloudUnavailable):vast.renewable_watchdog_update(self.lease,self.inst,row["deadline"]+100)
            send.assert_not_called()
    def test_startup_owner_script_size_restart_preserves_mutable_state_and_exact_identity(self):
        row=self.lease.read();cmd=watchdog.onstart(row)
        self.assertLess(len(cmd.encode()),4048)
        self.assertIn("if [ ! -s",cmd);self.assertIn("runner.lock",cmd);self.assertIn("state.lock",cmd)
        self.assertIn("$CONTAINER_API_KEY",cmd);self.assertNotIn("api-key",cmd)
        self.assertEqual(watchdog.parse_status(self.status(row),row)["deadline"],row["watchdogDeadline"])
        with self.assertRaises(ValueError):watchdog.parse_status(self.status(row).replace(b"42",b"99",1),row)
    def test_resume_never_starts_contract_with_expired_installed_watchdog(self):
        import remote_sensenova as remote
        row=self.lease.read();row.update(computeState="stopped",watchdogDeadline=int(time.time())-1)
        self.lease.write(row);self.client.account.return_value=dict(credit=10,canPay=True,spent=0)
        req=dict(id="b"*32,instanceId=42,desired="running")
        remote.change_compute(self.lease,self.path,req,dict(id=42,actual_status="stopped"),lambda:None)
        self.client.request.assert_not_called()
        self.assertIn("expired",json.loads((self.path/"compute-operation.json").read_text())["reason"])

if __name__=="__main__":unittest.main()
