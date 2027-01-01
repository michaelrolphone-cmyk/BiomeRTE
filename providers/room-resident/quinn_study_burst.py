"""Optional, exact prepared-item Quinn burst over an owner-started SSH tunnel.

The normal local route remains the default. Explicit bulk mode pauses only
prepared-item consumption between remotely qualified bursts, without moving
the cache or changing the resident's model, lane allocations, Android producer,
or schedule.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request
import fcntl
import http.client
import io
import json
import os
import tempfile
import time

MODEL = "qwen3.5-9b"
MODEL_SHA = "cd76ec205963b3b33350093e6904d9de16c4e666fd104e1f632d25c7f15f2a13"
PROJECTOR_SHA = "330d17547bfdbcd0e7a0cb3f4b06b4ceeac0aaa1e449122d9d66ef957aeb74b3"
PORT = 18778
_receipt = ContextVar("quinn_study_burst", default=None)


class BurstRequalifying(RuntimeError):
    """The same durable item can retry after its approved route recovers."""


def receipt_path(data):
    return Path(data) / "quinn-config" / "study-burst.json"


def mode_path(data):
    return Path(data) / "quinn-config" / "study-burst-mode.json"


def _read(path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError, TypeError):
        return None


def _atomic(path, value):
    if value is None:
        path.unlink(missing_ok=True)
        return
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".study-burst-")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(value, f, separators=(",", ":"))
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def _enabled(mode):
    return (isinstance(mode, dict) and mode.get("enabled") is True
            and mode.get("model") == MODEL and mode.get("lease") and mode.get("burst"))


def _ready(mode, receipt):
    return (_enabled(mode) and isinstance(receipt, dict)
            and receipt.get("burst") == mode.get("burst")
            and receipt.get("lease") == mode.get("lease")
            and receipt.get("model") == MODEL
            and receipt.get("modelSHA256") == MODEL_SHA
            and receipt.get("projectorSHA256") == PROJECTOR_SHA)


def wait_for_ready(data, check, prepared):
    # Explicit bulk mode leaves the producer independent and the durable
    # prepared input untouched while the authorized lease is asleep.
    if not prepared:
        return
    while True:
        check()
        mode = _read(mode_path(data))
        if not _enabled(mode) or _ready(mode, _read(receipt_path(data))):
            return
        time.sleep(.5)


def opt_out(data, expected=None):
    """Return to the normative local route; never change the resident model."""
    path = mode_path(data)
    with (path.parent / "study-burst.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        current = _read(path)
        if expected is not None and current != expected:
            return
        if isinstance(current, dict):
            _atomic(path, dict(current, enabled=False))
        _atomic(receipt_path(data), None)


def _retained_choice(data, mode):
    """Read existing owner-approved lease custody; never contact a provider."""
    if not isinstance(mode,dict) or mode.get("model") != MODEL or not mode.get("lease"):
        return None, "No retained Quinn burst is selected."
    data=Path(data)
    if (data/"vast-compute"/"budget-stop.json").exists():
        return None, "The existing rental budget guard stopped compute."
    matches=[]
    for p in (data/"quinn-rented"/"runs").glob("*/vast-lease.json"):
        row=_read(p)
        if isinstance(row,dict) and row.get("id")==mode["lease"]:
            matches.append((p.parent,row))
    if len(matches)!=1:
        return None, "The existing retained lease is unavailable."
    run,row=matches[0]
    if (row.get("state")!="active" or row.get("purpose")!="quinn"
            or row.get("retainDisk") is not True or (run/"stop").exists()
            or (run/"vast-budget-stop.json").exists()
            or not isinstance(row.get("deadline"),(int,float)) or row["deadline"]<=time.time()):
        return None, "The approved retained lease is no longer active."
    # No new monetary authorization is inferred. The same contract's exact
    # guardian and cycling watcher must still own it.
    watch=_read(run/"cycle-watcher.json") or {}
    try:
        for pid in (row.get("controllerPid"),watch.get("pid")):
            if type(pid) is not int or pid<=0:raise ProcessLookupError()
            os.kill(pid,0)
    except OSError:
        return None, "The retained lease controller is unavailable."
    import quinn_config
    try:
        selected=quinn_config.Store(data).read()["config"]["model"]
    except (OSError,ValueError,KeyError,TypeError):
        return None, "Quinn model selection is unavailable."
    if selected != MODEL:
        return None, "Select the attested standard Qwen model before using this retained burst."
    return row,None


def owner_status(data):
    mode=_read(mode_path(data))
    row,reason=_retained_choice(data,mode)
    status=dict(enabled=bool(_enabled(mode)),
                remoteReady=bool(_ready(mode,_read(receipt_path(data)))),
                available=row is not None,
                threshold=mode.get("threshold") if isinstance(mode,dict) else None)
    if row is not None:
        status["hourlyRate"]=row.get("rate")
    elif isinstance(mode,dict):
        status["reason"]=reason
    return status


def opt_in(data):
    """Explicit authenticated owner selection of the already approved lease.

    No provider operation occurs here. The independent guardian and queue
    watcher apply the existing configured budget and selected queue threshold.
    """
    path=mode_path(data)
    with (path.parent/"study-burst.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        mode=_read(path)
        if _enabled(mode):
            return owner_status(data)
        row,reason=_retained_choice(data,mode)
        if row is None:raise ValueError(reason)
        _atomic(receipt_path(data),None)
        _atomic(path,dict(mode,enabled=True))
        return owner_status(data)


# Private operational capture completion, independent of semantic note/overview
# content and of transient owner pause/captureDone flags.
def producer_complete_path(data):
    return Path(data) / "quinn-config" / "study-producer-complete.json"


def clear_producer_complete(data):
    path=producer_complete_path(data)
    if not path.parent.exists():
        return
    with (path.parent/"study-burst.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        _atomic(path,None)


def publish_producer_complete(data, handle, night, nomination_added, sections):
    if set(sections)!={"posts","likes","reposts","following"} or any(
            status not in ("complete","private","unavailable") for status in sections.values()):
        raise ValueError("Producer has not completed all intended profile sections")
    path=producer_complete_path(data)
    if not path.parent.exists():
        return
    with (path.parent/"study-burst.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        mode=_read(mode_path(data))
        if not _enabled(mode):
            return
        _atomic(path,dict(schema=1,burst=mode["burst"],handle=handle,night=night,
                          nominationAdded=nomination_added,sections=dict(sections),
                          completedAt=time.time(),compaction="pending"))


def producer_compaction(data,handle,night,status):
    path=producer_complete_path(data)
    if not path.parent.exists():
        return
    with (path.parent/"study-burst.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        row=_read(path);mode=_read(mode_path(data))
        if (isinstance(row,dict) and isinstance(mode,dict)
                and row.get("burst")==mode.get("burst")
                and row.get("handle")==handle and row.get("night")==night):
            _atomic(path,dict(row,compaction=status))


@contextmanager
def prepared_item(data, handle, section, key, prepared):
    mode = _read(mode_path(data)) if prepared else None
    receipt = _read(receipt_path(data))
    if not _enabled(mode):
        yield
        return
    marker = _receipt.set((Path(data), mode))
    try:
        yield
    finally:
        _receipt.reset(marker)


def wire(body):
    # llama.cpp's OpenAI-compatible server accepts per-request reasoning
    # budgets and Qwen's template switch; apply the existing chosen numbers,
    # never a new limit or a different sampling preset.
    result = dict(body)
    budget = result.pop("thinking_budget_tokens")
    result.pop("reasoning_effort", None)
    if budget == 0:
        result["reasoning_effort"] = "none"
    result["reasoning_budget_tokens"] = budget
    result["chat_template_kwargs"] = dict(result.get("chat_template_kwargs") or {},
                                           enable_thinking=budget != 0)
    return result


def _request(req, ticket):
    # Fixed local tunnel endpoint; never forward the local LM Studio token.
    if req.full_url != f"http://127.0.0.1:{PORT}/v1/chat/completions":
        raise ValueError("Unexpected burst endpoint")
    conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=None)
    sock = None
    phase, status, started = "connect", None, time.monotonic()
    try:
        if ticket is not None:
            ticket.check()
        conn.connect()
        sock = conn.sock
        if ticket is not None:
            ticket.bind(sock)
        phase = "send"
        conn.request("POST", "/v1/chat/completions", body=req.data,
                     headers=dict(req.header_items()))
        phase = "response-headers"
        with conn.getresponse() as response:
            status = response.status
            phase = "response-body"
            raw = response.read()
            if ticket is not None:
                ticket.check()
            if status >= 300:
                raise HTTPError(req.full_url, status, response.reason,
                                response.headers, io.BytesIO(raw))
            return status, raw
    except (OSError, http.client.HTTPException) as exc:
        if ticket is not None:
            ticket.check()
        print("Room study burst wire failure phase=%s status=%s error=%s errno=%s elapsed=%.3f" %
              (phase,status,type(exc).__name__,getattr(exc,"errno",None),time.monotonic()-started),flush=True)
        raise
    finally:
        if sock is not None and ticket is not None:
            ticket.unbind(sock)
        conn.close()


def complete(body, headers):
    import brain
    import model_log
    import resident_priority
    selected = _receipt.get()
    if selected is None or body.get("model") != MODEL:
        return brain._complete(body, headers)
    data, mode = selected
    receipt = _read(receipt_path(data))
    current = _read(mode_path(data))
    if not _enabled(current) or current.get("burst") != mode.get("burst"):
        return brain._complete(body, headers)
    if not _ready(current, receipt):
        raise BurstRequalifying("Selected burst is awaiting service requalification")
    mode = current
    start = time.monotonic()
    try:
        payload = wire(body)
        req = Request(f"http://127.0.0.1:{PORT}/v1/chat/completions",
                      headers={"Content-Type":"application/json"},
                      data=json.dumps(payload).encode())
        def decode(raw):
            result = json.loads(raw)
            if result.get("model") != MODEL:
                raise ConnectionError("Unexpected remote model")
            choice = result["choices"][0]
            if choice.get("finish_reason") == "length":
                raise brain.TruncatedResponse("Model output exceeded its token budget")
            answer = brain.parse(choice["message"]["content"])
            usage = result.get("usage") or {}
            print("Room study burst remote complete: lease=%s seconds=%.3f prompt=%s completion=%s"
                  % (receipt["lease"], time.monotonic()-start,
                     usage.get("prompt_tokens"), usage.get("completion_tokens")), flush=True)
            return answer
        return model_log.complete(brain.LOCAL, req, MODEL, decode, transport=_request)
    except resident_priority.Yielded:
        raise
    except brain.TruncatedResponse:
        # Existing study subdivision handles the actual configured output budget.
        print("Room study burst response truncated; retaining burst", flush=True)
        raise
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        print("Room study burst response error: %s; retaining burst" % type(exc).__name__, flush=True)
        raise
    except (OSError, http.client.HTTPException) as exc:
        # HTTP request/context errors are not evidence of service loss.
        if isinstance(exc, HTTPError) and exc.code < 500:
            print("Room study burst request HTTP %s; retaining burst" % exc.code, flush=True)
            raise
        resident_priority.check()
        with (mode_path(data).parent / "study-burst.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if _read(mode_path(data)) == mode and _read(receipt_path(data)) == receipt:
                _atomic(receipt_path(data), None)
        print("Room study burst transport unavailable: %s; awaiting requalification" % type(exc).__name__, flush=True)
        # Leave durable prepared ownership intact; the same item retries
        # after analysisActive is released and the watcher requalifies.
        raise BurstRequalifying(type(exc).__name__) from exc
