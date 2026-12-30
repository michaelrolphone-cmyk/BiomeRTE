"""Qualified local LM Studio native budget transport for structured resident calls.

The OpenAI-compatible endpoint ignored independent token budgets on the enrolled
model. The installed native SDK exposes and attests both controls. No model
loading, external transport, retry or change to the surrounding admission.
"""
import json
from pathlib import Path
import shutil
import subprocess
import threading

def supports(body, *, allow_no_output_limit=False):
    import quinn_config
    return (body.get('model') in quinn_config.SUPPORTED_MODELS
            and type(body.get('thinking_budget_tokens')) is int
            and (type(body.get('max_tokens')) is int
                 or (allow_no_output_limit and 'max_tokens' not in body)))

def request(req,ticket):
    """Return the existing model-log response envelope, from one native call."""
    if ticket is not None:ticket.check()
    body=json.loads(req.data)
    if not supports(body,allow_no_output_limit=True):raise ValueError('Invalid native Quinn budget')
    limit=body.get('max_tokens')
    if body['thinking_budget_tokens']<0 or (limit is not None and limit<=body['thinking_budget_tokens']):
        raise ValueError('Native Quinn allocation leaves no final-response space')
    node=shutil.which('node') or next((str(p) for p in (Path('/opt/homebrew/bin/node'),Path('/usr/local/bin/node'),Path.home()/'.lmstudio/.internal/utils/node') if p.is_file()),None)
    if not node:raise ValueError('Local LM Studio native SDK Node runtime unavailable')
    helper=Path(__file__).with_name('quinn_native_decision.mjs')
    p=subprocess.Popen([node,str(helper)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    # One uninterrupted communicate owns the complete stdin/stdout exchange.
    # POSIX Popen's timed communicate(input) followed by communicate(None)
    # can strand a partially written image at the pipe buffer boundary: its
    # next selector iteration never registers stdin, and Node waits for EOF
    # before even opening the model connection. Poll cancellation separately,
    # not the data transfer or generation. There is no inference deadline.
    done=threading.Event();result=[]
    def exchange():
        try:result.append((p.communicate(req.data),None))
        except BaseException as exc:result.append((None,exc))
        finally:done.set()
    worker=threading.Thread(target=exchange,name='quinn-native-exchange',daemon=True)
    worker.start()
    try:
        while not done.wait(.25):
            if ticket is not None:ticket.check()
        if ticket is not None:ticket.check()
        value,error=result[0]
        if error is not None:raise error
        raw,err=value
    except BaseException:
        # Explicit owner cancellation (or a transport failure) terminates
        # only this client. Never call communicate concurrently on its pipes.
        # The Node helper cancels its own native prediction and disconnects.
        if p.poll() is None:
            try:p.terminate()
            except ProcessLookupError:pass
        if not done.wait(10) and p.poll() is None:
            try:p.kill()
            except ProcessLookupError:pass
        done.wait()
        worker.join()
        raise
    worker.join()
    if p.returncode:
        raise ValueError('Local Quinn native SDK decision failed; no action dispatched')
    try:result=json.loads(raw)
    except (ValueError,UnicodeDecodeError) as exc:
        raise ValueError('Invalid native Quinn decision receipt') from exc
    native=result.get('nativePrediction') or {}
    if (result.get('model')!=body['model'] or native.get('transport')!='lmstudio-sdk'
        or native.get('appliedReasoningBudget')!=body['thinking_budget_tokens']
        or 'appliedOutputLimit' not in native or native.get('appliedOutputLimit')!=limit):
        raise ValueError('Native Quinn budget receipt does not match the admitted decision')
    # The existing decoder refuses explicit length stops, including valid
    # prefixes. All other abnormal stops also remain non-dispatchable.
    if native.get('stopReason') not in ('eosFound','stopStringFound','maxPredictedTokensReached','contextLengthReached'):
        raise ValueError('Native Quinn decision did not complete normally')
    return 200,raw
