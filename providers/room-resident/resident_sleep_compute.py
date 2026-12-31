"""Local reconciliation only. The existing SenseNova supervisor owns all GPU I/O.

A tagged compute-control.json is the durable sleep receipt. No orphan "resume"
list can outlive a replacement command, owner intervention or contract change.
"""
from collections import Counter
import json

import remote_sensenova as remote
import vast_compute as vast
import vast_watchdog
from mflux_jobs import check_id


_LABELS = {
    "ready": "ready",
    "pause-requested": "stop requested, awaiting confirmation",
    "stopped": "compute off, disk retained",
    "resume-requested": "resume requested, awaiting readiness",
    "owner-paused": "compute off, owner controls resume",
    "owner-running": "owner requested compute during sleep",
    "unattributed": "compute off, scheduled stop unverified, manual resume needed",
    "unsupported": "retained-disk control unavailable",
    "unqualified": "waiting for qualification or repair",
    "blocked": "control blocked by owner, lease or budget",
    "pause-blocked": "provider stop unconfirmed",
    "resume-blocked": "resume blocked, owner review needed",
    "busy": "control busy, checking again",
    "invalid": "session receipts inconsistent or unreadable",
    "pending": "worker in transition",
}


def _our_stop(path, request, lease):
    """Require a matching provider operation, even if shutdown was observed.

    A disk found already off may belong to an independent provider/owner stop.
    A lost PUT acknowledgement is resolved by the later verified lease.
    """
    file = path / "compute-operation.json"
    if not file.exists():
        return False
    op = json.loads(file.read_text())
    return (op.get("id") == request["id"] and op.get("instanceId") == lease["id"]
            and op.get("desired") == "stopped" and op.get("outcome") in ("accepted", "unconfirmed")
            and request["requestedAt"] <= op["issuedAt"] <= lease["computeVerifiedAt"])


def _step(path, control, asleep, window_id, now, window_start):
    state, lease, request, submit = control
    if not lease or lease.get("state") != "active" or state.get("released"):
        return "blocked"
    if not state.get("retainDiskControl") or not lease.get("retainDisk"):
        return "unsupported"
    if state.get("status") in ("starting", "leased", "installing", "repair-needed"):
        return "unqualified"
    if (state.get("id") != path.name or not lease.get("id") or state.get("instanceId") != lease["id"]
            or (state.get("profile") or {}).get("purpose", "decision") != "decision"):
        return "invalid"
    if ((path / "stop").exists() or (path / "vast-budget-stop.json").exists()
            or now >= lease["deadline"]
            or (lease.get("sessionDeadline") is not None and now >= lease["sessionDeadline"])):
        return "blocked"
    if state.get("status") in ("pause-blocked", "resume-blocked"):
        return state["status"]
    if not state.get("readiness") or state.get("repairableFailure"):
        return "unqualified"

    scheduled = request and request.get("sleepWindow")
    if request is not None:
        check_id(request.get("id"))
        if (request.get("schema") != 1 or request.get("instanceId") != lease["id"]
                or request.get("desired") not in ("running", "stopped")
                or (scheduled and request.get("sessionId") != path.name)):
            return "invalid"
        if request["desired"] == "stopped":
            if not (state.get("status") == "paused" and state.get("providerState") == "stopped"
                    and lease.get("computeState") == "stopped"):
                return "pause-requested"
            if not scheduled:
                return "resume-blocked" if request.get("reason") == "resume-failed" else "owner-paused"
            if not _our_stop(path, request, lease):
                return "unattributed"
            if asleep:
                return "stopped"
            if lease.get("watchdogVersion") == vast_watchdog.VERSION and now >= lease["watchdogDeadline"]:
                return "blocked"
            # An edited schedule or downtime can skip the normal wake boundary.
            # Ownership follows this exact stop, not today's date.
            submit("running", sleep_window=scheduled, now=now)
            return "resume-requested"
        if asleep and not scheduled:
            override = (request["requestedAt"] >= window_start if window_start is not None
                        else request.get("ownerResumedWindow") == window_id)
            if override:
                return "owner-running"
    # A transient transport loss does not stop billing or disqualify a
    # previously loaded worker from the supervisor's pause protocol.
    if (state.get("status") not in ("ready", "connection-delayed")
            or lease.get("computeState") != "running"):
        return "resume-requested" if request else "pending"
    if not asleep:
        return "ready" if state.get("status") == "ready" else "pending"
    submit("stopped", sleep_window=window_id, now=now)
    return "pause-requested"


def reconcile(data, asleep, window_id, now, *, window_start=None):
    """Poll from the service thread. Never wait on a CLI lock or call Vast."""
    rows = []
    for path in sorted(remote.sessions(data).glob("*")):
        if not path.is_dir() or path.is_symlink():
            continue
        try:
            check_id(path.name)
        except ValueError:
            continue
        try:
            receipt = path / "vast-lease.json"
            if not receipt.exists():
                session = path / "session.json"
                if not session.exists() or json.loads(session.read_text()).get("status") != "ready":
                    continue
                rows.append(dict(id=path.name, status="invalid"))
                continue
            if json.loads(receipt.read_text()).get("state") in ("released", "rejected"):
                continue
            with remote.compute_control(data, path.name, blocking=False) as control:
                if vast.shared_stop_fact(vast.Settings(data)):
                    status = "blocked"
                else:
                    status = _step(path, control, asleep, window_id, now, window_start)
        except BlockingIOError:
            status = "busy"
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            status = "invalid"
        rows.append(dict(id=path.name, status=status))

    counts = Counter(row["status"] for row in rows)
    if not rows:
        return dict(status="none", summary="No active SenseNova rental", sessions=[])
    summary = ", ".join((str(n) + " " if len(rows) > 1 else "") + _LABELS[key] for key, n in counts.items())
    return dict(status=rows[0]["status"] if len(counts) == 1 else "mixed",
                summary="SenseNova " + summary, sessions=rows)
