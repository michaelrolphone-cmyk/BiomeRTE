import json,unittest
from unittest.mock import Mock,patch
import bridge,handset

class ReceiptLineage(unittest.TestCase):
    def test_snapshot_post_uses_latest_acknowledged_operation_not_failed_receipt_retry(self):
        q=bridge.Handset('test','play','emulator-5580');self.addCleanup(q.worker.shutdown)
        q.receipt={'id':'one','ok':True}
        with patch.object(bridge,'call',side_effect=[OSError('lost ack'),(200,{},b'{}'),(200,{},b'{}')]) as call:
            with self.assertRaises(OSError):q.acknowledge()
            self.assertIsNone(q.last_observed_receipt)
            q.acknowledge()
            q.post('/api/handset',{'package':'example'})
            body=json.loads(call.call_args.args[3])
            self.assertEqual(body['afterReceipt'],'one')
        self.assertFalse(q.pending)
    def test_stream_packet_carries_same_lineage_and_does_not_change_action_args(self):
        q=bridge.Handset('test','play','emulator-5580');self.addCleanup(q.worker.shutdown)
        q.refresh_at=float('inf');q.inventory=['example'];q.receipt={'id':'one','ok':True}
        q.capture_stream=Mock();q.capture_stream.take.return_value=('example/.A',720,1280,b'',b'')
        with patch.object(bridge,'call',return_value=(200,{},b'{}')) as call,patch.object(handset,'observation',return_value={'package':'example','sensitive':False,'blocked':'','view':'a'*64}):
            q.acknowledge();q.poll()
            q.capture_stream.take.assert_called_once_with(q.after_input)
            payload=call.call_args.args[3];size=int.from_bytes(payload[:4],'big')
            self.assertEqual(json.loads(payload[4:4+size])['afterReceipt'],'one')
