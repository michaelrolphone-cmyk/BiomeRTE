"""Native independent thinking and total output custody without model calls."""
import json,sqlite3,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import brain,model_log,quinn_config,quinn_native_decision,thought_budget

MODEL=quinn_config.MODEL_ALIAS

def body(n=4096):
    return dict(model=MODEL,temperature=1.,top_p=.95,top_k=20,min_p=0.,presence_penalty=1.5,repeat_penalty=1.,reasoning_effort='high',thinking_budget_tokens=n,stream=False,messages=[{'role':'user','content':'Neutral decision'}],response_format={'type':'json_schema','json_schema':{'name':'decision','schema':{'type':'object'}}})

def receipt(b,stop='eosFound',content='{"operation":{"action":"think"}}'):
    native=dict(transport='lmstudio-sdk',stopReason=stop,appliedReasoningBudget=b['thinking_budget_tokens'],appliedOutputLimit=b['max_tokens'],reasoningTokens=12,reasoningSource='tokenized returned field')
    return json.dumps(dict(model=MODEL,choices=[dict(finish_reason='length' if stop=='maxPredictedTokensReached' else 'stop',message=dict(content=content,reasoning_content='neutral'))],usage=dict(prompt_tokens=20,completion_tokens=24,total_tokens=44),nativePrediction=native)).encode()

class NativeBudget(unittest.TestCase):
    def test_decision_cap_uses_existing_final_reserve_and_exact_lane_budget(self):
        for n in (0,256,4096,8192):
            original=body(n);frozen=json.dumps(original)
            b=brain.selective_reasoning_body(original,'resident_decision')
            self.assertEqual(b['thinking_budget_tokens'],n)
            self.assertEqual(b['max_tokens'],n+thought_budget.FINAL_RESERVE)
            self.assertEqual({k:v for k,v in b.items() if k!='max_tokens'},original)
            self.assertEqual(json.dumps(original),frozen)
        custom=dict(body(),max_tokens=5500)
        self.assertEqual(brain.selective_reasoning_body(custom,'resident_decision',configured_output=True)['max_tokens'],5500)
        self.assertEqual(brain.selective_reasoning_body(custom,'resident_decision')['max_tokens'],4864)
        smaller=dict(body(),max_tokens=4490)
        self.assertEqual(brain.selective_reasoning_body(smaller,'resident_decision')['max_tokens'],4490)
    def test_authorship_and_ordinary_language_not_bounded_by_decision_reserve(self):
        for kind in ('field_author','reply','caption','conversation_view'):
            b=dict(body(),max_tokens=7000)
            self.assertIs(brain.selective_reasoning_body(b,kind),b)
            self.assertIs(brain.selective_reasoning_body(body(),kind).__class__,dict)
            self.assertNotIn('max_tokens',brain.selective_reasoning_body(body(),kind))
    def test_native_entry_logs_and_refuses_incomplete_or_length_stop(self):
        with tempfile.TemporaryDirectory() as folder:
            data=Path(folder)
            token=model_log.context.set((data,'resident_decision'))
            try:
                for stop,content,expected in [('eosFound','{"operation":{"action":"think"}}',None),
                       ('maxPredictedTokensReached','{"operation":{"action":"think"}}',brain.TruncatedResponse),
                       ('eosFound','{"operation":',json.JSONDecodeError)]:
                    def native(req,ticket):
                        b=json.loads(req.data)
                        self.assertEqual(b['max_tokens'],4864)
                        return 200,receipt(b,stop,content)
                    with patch.object(quinn_native_decision,'request',side_effect=native) as call:
                        if expected:
                            with self.assertRaises(expected):brain.complete_deliberation(body(),{},'resident_decision')
                        else:self.assertEqual(brain.complete_deliberation(body(),{},'resident_decision'),dict(operation={'action':'think'}))
                    self.assertEqual(call.call_count,1)
            finally:model_log.context.reset(token)
            with sqlite3.connect(data/'room.sqlite') as db:
                rows=db.execute('select status,request,response,error from model_calls order by id').fetchall()
                self.assertEqual(len(rows),3)
                self.assertEqual([r[3] for r in rows],[None,'TruncatedResponse','JSONDecodeError'])
                self.assertEqual(model_log.usage(rows[0][2],MODEL)['reasoningSource'],'tokenized returned field')
                self.assertEqual(model_log.usage(rows[0][2],MODEL)['appliedReasoningBudget'],4096)
    def test_native_transport_exact_receipt_rejects_mismatched_or_abnormal(self):
        import urllib.request
        from types import SimpleNamespace
        b=brain.selective_reasoning_body(body(),'resident_decision')
        req=urllib.request.Request('http://127.0.0.1:1234/v1/chat/completions',data=json.dumps(b).encode())
        for stop,change,valid in [('eosFound',{},True),('userStopped',{},False),('eosFound',{'appliedReasoningBudget':64},False),('eosFound',{'appliedOutputLimit':8},False)]:
            r=json.loads(receipt(b,stop));r['nativePrediction'].update(change)
            child=SimpleNamespace(returncode=0,communicate=lambda *a,**k:(json.dumps(r).encode(),b''))
            with patch.object(quinn_native_decision.subprocess,'Popen',return_value=child),patch.object(quinn_native_decision.shutil,'which',return_value='/node'):
                if valid:self.assertEqual(quinn_native_decision.request(req,None)[0],200)
                else:
                    with self.assertRaises(ValueError):quinn_native_decision.request(req,None)
    def test_existing_explicit_cancel_only_terminates_own_native_client(self):
        import urllib.request
        from resident_priority import Ticket,Yielded
        from unittest.mock import Mock
        b=brain.selective_reasoning_body(body(),'resident_decision');ticket=Ticket()
        req=urllib.request.Request('http://127.0.0.1:1234/v1/chat/completions',data=json.dumps(b).encode())
        import threading
        child=Mock()
        stopped=threading.Event()
        def cancelled(*a,**k):
            ticket.cancel()
            stopped.wait()
            return b'',b''
        child.communicate.side_effect=cancelled;child.poll.return_value=None
        child.terminate.side_effect=stopped.set
        with patch.object(quinn_native_decision.subprocess,'Popen',return_value=child),patch.object(quinn_native_decision.shutil,'which',return_value='/node'),self.assertRaises(Yielded):
            quinn_native_decision.request(req,ticket)
        child.terminate.assert_called_once();child.kill.assert_not_called()
        child.communicate.assert_called_once_with(req.data)
