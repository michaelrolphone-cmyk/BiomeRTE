import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.request import Request

import model_log

class InferenceLifetime(unittest.TestCase):
    def test_response_wait_is_not_bounded_by_call_type_or_elapsed_time(self):
        with tempfile.TemporaryDirectory() as directory:
            data=Path(directory)
            for kind in ('resident_decision','resident_reflect','direct_action','plan','preflight','decision','conversation_view','reply'):
                token=model_log.context.set((data,kind))
                try:
                    client=Mock()
                    response=io.BytesIO(b'{"ok":true}')
                    client.open.return_value=response
                    req=Request('http://127.0.0.1:1234/v1/chat/completions',data=b'{}')
                    with patch.object(model_log.time,'monotonic',side_effect=[1,901]):
                        self.assertEqual(model_log.complete(client,req,'local',json.loads),{'ok':True})
                    client.open.assert_called_once_with(req,timeout=None)
                    with model_log.connect(data) as db:
                        status,elapsed,error=db.execute('SELECT status,elapsed,error FROM model_calls ORDER BY id DESC LIMIT 1').fetchone()
                    self.assertEqual((status,elapsed,error),(200,900000,None))
                finally:
                    model_log.context.reset(token)

    def test_real_transport_failure_is_returned_and_logged(self):
        with tempfile.TemporaryDirectory() as directory:
            data=Path(directory);token=model_log.context.set((data,'resident_decision'))
            try:
                client=Mock();client.open.side_effect=ConnectionResetError('Disconnected')
                req=Request('http://127.0.0.1:1234/v1/chat/completions',data=b'{}')
                with self.assertRaises(ConnectionResetError):
                    model_log.complete(client,req,'local',json.loads)
                with model_log.connect(data) as db:
                    self.assertEqual(db.execute('SELECT error FROM model_calls').fetchone()[0],'ConnectionResetError')
            finally:model_log.context.reset(token)

if __name__=='__main__':unittest.main()
