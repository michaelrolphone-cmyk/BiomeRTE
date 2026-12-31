import json, os, pathlib, tempfile, time, unittest
from unittest.mock import patch
import rental_cpu as cpu
import vast_compute as vast
from test_vast_compute import FakeClient

class FutureRentalLifecycle(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.data=pathlib.Path(self.tmp.name);self.settings=vast.Settings(self.data)
        self.settings.update(credit=10,target='rented')
        self.path=self.data/'future-provider'/'jobs'/'neutral';self.path.mkdir(parents=True)
        self.client=FakeClient();self.lease=vast.Lease(self.settings,self.path,self.client)
        self.profile=dict(purpose='future-provider',independentTarget=True,networkGB=1,diskGB=20)
    def admit(self):
        original=self.client.request
        def checked(path,method='GET',data=None):
            if method=='PUT':
                self.assertEqual(list(vast.lease_paths(self.data)),[self.lease.receipt.resolve()])
                self.assertEqual(self.lease.read()['state'],'creating')
            return original(path,method,data)
        with patch.object(self.client,'request',side_effect=checked),patch.object(self.lease,'start_guard'):
            return self.lease.create(dict(id='neutral'),self.profile)
    def test_future_lifecycle_and_exact_primary_demand(self):
        row=self.admit()
        self.assertEqual(sum(m=='PUT' for _,m,_ in self.client.calls),1)
        instance=dict(id=row['id'],label=row['label'],actual_status='running',ssh_host='neutral.invalid',ssh_port=22)
        self.client.rows=[instance]
        self.assertEqual(len(cpu.inventory(self.settings,self.client)),1)
        original=self.lease.receipt.read_bytes()
        with patch.object(cpu,'remote_command',side_effect=[dict(quiescent=True,outcome='preempted'),dict(outcome='ready')]) as remote:
            self.assertTrue(self.lease.preempt_auxiliary(instance,reserve_bytes=1000)['quiescent'])
            self.assertEqual(cpu.primary_reserve(cpu.Host(self.lease.receipt,row,instance)),1000)
            self.assertEqual(self.lease.preempt_auxiliary(instance,resume=True,reserve_bytes=500)['outcome'],'ready')
            self.assertEqual([c.args[2]['mode'] for c in remote.call_args_list],['preempt','resume'])
        self.assertEqual(self.lease.receipt.read_bytes(),original)
        with patch.object(cpu,'remote_command') as remote:
            with self.assertRaises(vast.CloudUnavailable):self.lease.preempt_auxiliary(dict(instance,label='wrong'))
            remote.assert_not_called()
        self.lease.write(dict(row,retainDisk=True,computeState='stopped',computeVerifiedAt=time.time()))
        self.assertEqual(cpu.inventory(self.settings,self.client),[])
        self.lease.write(dict(row,state='released'))
        self.assertEqual(cpu.inventory(self.settings,self.client),[])
        self.assertEqual(list(vast.lease_paths(self.data)),[self.lease.receipt.resolve()])
    def test_index_failure_prevents_purchase(self):
        with patch.object(self.lease,'register_receipt',side_effect=OSError('storage unavailable')):
            with self.assertRaises(OSError):self.lease.create(dict(id='neutral'),self.profile)
        self.assertFalse(self.client.calls)
    def test_future_index_floor_and_duplicate_video(self):
        row=self.admit()
        self.lease.write(dict(row,purpose='video'))
        other=self.data/'second-future-provider'/'job';other.mkdir(parents=True)
        lease=vast.Lease(self.settings,other,self.client)
        with self.assertRaises(vast.RentalBusy):
            lease.create(dict(id='other'),dict(self.profile,purpose='video'))
        self.assertEqual(sum(m=='PUT' for _,m,_ in self.client.calls),1)
        self.settings.update(credit=1)
        self.assertEqual(cpu.inventory(self.settings,self.client),[])
    def test_outside_owner_data_not_registered(self):
        with tempfile.TemporaryDirectory() as other:
            lease=vast.Lease(self.settings,pathlib.Path(other),self.client)
            with self.assertRaises(vast.CloudUnavailable):lease.create(dict(id='neutral'),self.profile)
        self.assertFalse(self.client.calls)
if __name__=='__main__':unittest.main()
