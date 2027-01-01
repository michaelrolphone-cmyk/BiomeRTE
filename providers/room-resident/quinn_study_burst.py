"""Optional, exact prepared-item Quinn burst over an owner-started SSH tunnel.

The normal local route remains the default. The private burst receipt names
only already-prepared item keys; it never transfers the cache or changes the
resident's selected model, lane allocations, Android producer, or schedule.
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


def receipt_path(data):
    return Path(data) / "quinn-config" / "study-burst.json"


def _read(path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError, TypeError):
        return None


def _replace(path, expected, updated):
    # The owner start/stop operation takes the same receipt lock.
    # A failed cleanup must not turn a committed note into a retry.
    try:
        with (path.parent / "study-burst.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if _read(path) != expected:
                return
            if updated is None:
                path.unlink(missing_ok=True)
                return
            fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".study-burst-")
            try:
                with os.fdopen(fd, "w") as f:
                    json.dump(updated, f, separators=(",", ":"))
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(temporary, path)
            finally:
                Path(temporary).unlink(missing_ok=True)
    except OSError:
        print("Room study burst receipt cleanup unavailable", flush=True)


@contextmanager
def prepared_item(data, handle, section, key, prepared):
    path = receipt_path(data)
    receipt = _read(path) if prepared else None
    item = [handle, section, key]
    if not (isinstance(receipt, dict) and receipt.get("model") == MODEL
            and receipt.get("modelSHA256") == MODEL_SHA
            and receipt.get("projectorSHA256") == PROJECTOR_SHA
            and receipt.get("lease") and item in receipt.get("items", [])):
        yield
        return
    marker = _receipt.set((path, receipt, item))
    try:
        yield
    except BaseException:
        raise
    else:
        # The caller has committed the durable note at this point.
        current = _read(path)
        if isinstance(current, dict) and current.get("burst") == receipt.get("burst"):
            remaining = [x for x in current.get("items", []) if x != item]
            _replace(path, current, dict(current, items=remaining) if remaining else None)
    finally:
        _receipt.reset(marker)


def wire(body):
    # llama.cpp's OpenAI-compatible server accepts per-request reasoning
    # budgets and Qwen's template switch; apply the existing chosen numbers,
    # never a new limit or a different sampling preset.
    result = dict(body)
    budget = result.pop("thinking_budget_tokens")
    result.pop("reasoning_effort", None)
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
    try:
        if ticket is not None:
            ticket.check()
        conn.connect()
        sock = conn.sock
        if ticket is not None:
            ticket.bind(sock)
        conn.request("POST", "/v1/chat/completions", body=req.data,
                     headers=dict(req.header_items()))
        with conn.getresponse() as response:
            raw, status = response.read(), response.status
            if ticket is not None:
                ticket.check()
            if status >= 300:
                raise HTTPError(req.full_url, status, response.reason,
                                response.headers, io.BytesIO(raw))
            return status, raw
    except (OSError, http.client.HTTPException):
        if ticket is not None:
            ticket.check()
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
    path, receipt, item = selected
    current = _read(path)
    if not (isinstance(current, dict) and current.get("burst") == receipt.get("burst")
            and item in current.get("items", [])):
        return brain._complete(body, headers)
    start = time.monotonic()
    try:
        payload = wire(body)
        req = Request(f"http://127.0.0.1:{PORT}/v1/chat/completions",
                      headers={"Content-Type":"application/json"},
                      data=json.dumps(payload).encode())
        def decode(raw):
            result = json.loads(raw)
            if result.get("model") != MODEL:
                raise ValueError("Unexpected remote model")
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
    except (OSError, http.client.HTTPException, ValueError, KeyError, IndexError, TypeError):
        # A real failed remote request leaves the prepared item owned by the
        # same consumer. Disable this burst and fall back to the local model;
        # no record is committed until the normal complete analysis returns.
        resident_priority.check()
        now = _read(path)
        if isinstance(now, dict) and now.get("burst") == receipt.get("burst"):
            _replace(path, now, None)
        print("Room study burst unavailable; returned to local Quinn", flush=True)
        return brain._complete(body, headers)
