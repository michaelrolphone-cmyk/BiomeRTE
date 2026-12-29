"""Qualified local LM Studio native budget transport for resident decisions only.

The OpenAI-compatible endpoint ignored independent token budgets on the enrolled
model. The installed native SDK exposes and attests both controls. No model
loading, external transport, retry or change to the surrounding admission.
"""
import json
from pathlib import Path
import shutil
import subprocess

def supports(body):
    import quinn_config
    return body.get('model')==quinn_config.MODEL_ALIAS and type(body.get('thinking_budget_tokens')) is int and type(body.get('max_tokens')) is int

def request(req,ticket):
    """Return the existing model-log response envelope, from one native call."""
    if ticket is not None:ticket.check()
    body=json.loads(req.data)
    if not supports(body):raise ValueError('Invalid native Quinn decision budget')
    if body['thinking_budget_tokens']<0 or body['max_tokens']<=body['thinking_budget_tokens']:
        raise ValueError('Native Quinn allocation leaves no final-response space')
    node=shutil.which('node') or next((str(p) for p in (Path('/opt/homebrew/bin/node'),Path('/usr/local/bin/node'),Path.home()/'.lmstudio/.internal/utils/node') if p.is_file()),None)
    if not node:raise ValueError('Local LM Studio native SDK Node runtime unavailable')
    helper=Path(__file__).with_name('quinn_native_decision.mjs')
    p=subprocess.Popen([node,str(helper)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    try:
        payload=req.data
        while True:
            try:
                raw,err=p.communicate(payload,timeout=.25)
                break
            except subprocess.TimeoutExpired:
                payload=None
                if ticket is not None:ticket.check()
        if ticket is not None:ticket.check()
    except BaseException:
        # The Node helper uses the documented per-prediction cancel() on
        # SIGTERM, then disconnects. Never stop an unrelated model/client.
        if p.poll() is None:p.terminate()
        try:p.communicate(timeout=10)
        except subprocess.TimeoutExpired:p.kill();p.communicate()
        raise
    if p.returncode:
        raise ValueError('Local Quinn native SDK decision failed; no action dispatched')
    try:result=json.loads(raw)
    except (ValueError,UnicodeDecodeError) as exc:
        raise ValueError('Invalid native Quinn decision receipt') from exc
    native=result.get('nativePrediction') or {}
    if (result.get('model')!=body['model'] or native.get('transport')!='lmstudio-sdk'
        or native.get('appliedReasoningBudget')!=body['thinking_budget_tokens']
        or native.get('appliedOutputLimit')!=body['max_tokens']):
        raise ValueError('Native Quinn budget receipt does not match the admitted decision')
    # The existing decoder refuses explicit length stops, including valid
    # prefixes. All other abnormal stops also remain non-dispatchable.
    if native.get('stopReason') not in ('eosFound','stopStringFound','maxPredictedTokensReached','contextLengthReached'):
        raise ValueError('Native Quinn decision did not complete normally')
    return 200,raw
