"""Room civil-time sleep, independent of owner control and the GPU supervisor."""
from datetime import date, datetime, timedelta
from functools import lru_cache
import re
import threading
import time
from zoneinfo import ZoneInfo

ZONE = ZoneInfo("America/Boise")
DEFAULT = "00:00"
DURATION = timedelta(hours=8)
DAY = timedelta(days=1)


@lru_cache(maxsize=16)
def _bounds(day, start):
    # Compute each endpoint on the local calendar, including across DST.
    bedtime = datetime.fromisoformat(f"{day}T{start}").replace(tzinfo=ZONE)
    return dict(id=day.isoformat(), start=bedtime.timestamp(), end=(bedtime + DURATION).timestamp(),
                previousEnd=(bedtime - DAY + DURATION).timestamp(), nextStart=(bedtime + DAY).timestamp(),
                endLabel=(bedtime + DURATION).strftime("%H:%M"))


def _local(stamp):
    return datetime.fromtimestamp(stamp, ZONE).strftime("%Y-%m-%dT%H:%M")


def _calendar_date(value):
    if not isinstance(value,str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}",value):
        raise ValueError("Choose a Boise calendar date")
    return date.fromisoformat(value)


def _local_stamp(value, fold=0):
    if (not isinstance(value,str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T(?:[01][0-9]|2[0-3]):[0-5][0-9]",value)
            or type(fold) is not int or fold not in (0,1)):
        raise ValueError("Use a Boise local date and time")
    civil = datetime.fromisoformat(value)
    stamp = civil.replace(tzinfo=ZONE,fold=fold).timestamp()
    if datetime.fromtimestamp(stamp,ZONE).replace(tzinfo=None) != civil:
        raise ValueError("That local time does not exist on this daylight-saving date")
    return stamp


def _overrides(world):
    return getattr(world,"s",{}).get("sleepOverrides") or {}


def _effective(day, start, overrides):
    result = _bounds(day,start).copy()
    record = overrides.get(day.isoformat())
    if record:
        result.update(start=record["startAt"],end=record["endAt"],
                      endLabel=datetime.fromtimestamp(record["endAt"],ZONE).strftime("%H:%M"),
                      override=True)
    return result


def _validate_interval(record, start, overrides):
    day = _calendar_date(record["night"])
    before = _effective(day-DAY,start,overrides)
    after = _effective(day+DAY,start,overrides)
    if not before["end"] <= record["startAt"] < record["endAt"] <= after["start"]:
        raise ValueError("One-night sleep must end after it starts without overlapping neighboring nights")


def _override(spec, start, overrides, now):
    if (not isinstance(spec,dict) or not {"night","start"}.issubset(spec) or
            set(spec)-{"night","start","end","startFold","endFold"}):
        raise ValueError("Choose a night and its local start time, with an optional wake time")
    day = _calendar_date(spec["night"])
    start_at = _local_stamp(spec["start"],spec.get("startFold",0))
    custom_wake = spec.get("end") is not None
    end_at = (_local_stamp(spec["end"],spec.get("endFold",0)) if custom_wake else
              _bounds(day,start)["end"])
    record = dict(night=day.isoformat(),start=_local(start_at),end=_local(end_at),
                  startAt=start_at,endAt=end_at,customWake=custom_wake,
                  startFold=datetime.fromtimestamp(start_at,ZONE).fold,
                  endFold=datetime.fromtimestamp(end_at,ZONE).fold)
    if end_at <= now:
        raise ValueError("Choose a one-night interval that has not already ended")
    _validate_interval(record,start,overrides)
    return record


def _pending(overrides,now):
    return next((v for v in sorted(overrides.values(),key=lambda r:r["startAt"])
                 if v["endAt"]>now),None)


def window(world, now=None):
    """Last actual scheduled interval, including a dated one-off night. """
    now = time.time() if now is None else now
    day = datetime.fromtimestamp(now, ZONE).date()
    start = getattr(world, "sleep_start", DEFAULT)
    overrides = _overrides(world)
    # Use real adjacent intervals, not a fixed clock-day assumption.
    lo=hi=day
    candidates=[_effective(day,start,overrides)]
    # At a delayed cross-midnight bedtime the two preceding intervals may
    # lie on dates further back than yesterday; enumerate actual neighbors.
    while sum(v["start"]<=now for v in candidates)<2:
        lo-=DAY
        candidates.append(_effective(lo,start,overrides))
    while not any(v["start"]>now for v in candidates):
        hi+=DAY
        candidates.append(_effective(hi,start,overrides))
    candidates.sort(key=lambda n:(n["start"],n["id"]))
    past = [v for v in candidates if v["start"]<=now]
    upcoming = [v for v in candidates if v["start"]>now]
    current = past[-1].copy()
    current.update(previousEnd=past[-2]["end"],nextStart=upcoming[0]["start"],
                   nextEnd=upcoming[0]["end"],nextId=upcoming[0]["id"])
    return current


def asleep(world, now=None):
    if not hasattr(world, "sleep_start"):
        return False  # Isolated world simulations have no resident service clock.
    now = time.time() if now is None else now
    return now < window(world, now)["end"]


def require_awake(world, now=None):
    if asleep(world, now):
        raise ValueError("Resident is asleep")


class ManualProvider:
    """A manual SenseNova selection can span multiple calls or a screen outage."""
    def __init__(self, service, provider):
        self.world, self.provider = service.world, provider
        self.generation = getattr(self.world, "sleep_generation", 0)
        self.state = getattr(provider, "state", None)  # Preserve the worker's episode context budget.

    def check(self):
        require_awake(self.world)
        if self.generation != getattr(self.world, "sleep_generation", 0):
            raise ValueError("Sleep interrupted SenseNova selection")

    def predict(self, payload):
        self.check()
        response = self.provider.predict(payload)
        self.check()
        return response


def configure(service, now=None):
    w = service.world
    with w.lock, w.db:
        w.sleep_service = service
        w.sleep_start = w.s.get("sleepStart", DEFAULT)
        w.sleep_generation = 0
        service.sleep_changed = threading.Event()
        service.sleep_compute = dict(status="checking", summary="Checking SenseNova")
        sync(w, time.time() if now is None else now)


def sync(world, now, *, edited=False):
    """Called under the world lock before any tick can advance an effect."""
    service = world.sleep_service
    s = world.s
    night = window(world, now)
    sleeping = now < night["end"]
    previous = s.get("sleepBeganAt")
    current = night["start"] if sleeping else None
    # A restart or suspended Mac may have crossed *both* boundaries.
    missed = not sleeping and s["time"] < night["start"] <= now and not edited
    if previous == current and not edited and not missed:
        return sleeping
    service.epoch += 1
    world.sleep_generation += 1
    if current is None:
        s.pop("sleepBeganAt", None)
    else:
        s["sleepBeganAt"] = current
    if not sleeping and (previous is not None or missed):
        # SenseNova needs a post-wake frame even when the room revision is unchanged.
        service.eye = service.eye_revision = None
        service.eye_at = 0
    if sleeping or missed or previous is not None:
        if sleeping or missed:
            world.finish_recording(now, interrupted=True)
            world.fit.cancel(now)
            world.fit.release(now)
        for field in ("residentPendingAndroid", "activity"):
            action = s.get(field)
            if action and (sleeping or missed or action.get("sleepInterrupted")):
                # An input already sent can still report its actual outcome.
                # Move it out of the body slot, accept only its matching receipt
                # during sleep, and retire unresolved input before waking.
                if sleeping and action.get("issued") and action["action"] == "phone":
                    action["sleepInterrupted"] = True
                    if field == "activity":
                        s["residentPendingAndroid"] = action
                        s["activity"] = None
                    continue
                if action.get("issued"):
                    action["outcomeUncertain"] = True
                world.finish(now, "Interrupted by scheduled sleep", pending_android=field != "activity")
        from comfort import energy_rate
        # No daytime time step, motion completion, or replay after an overnight gap.
        start = max(s["time"], previous if previous is not None else night["start"])
        elapsed = max(0, min(now, night["end"]) - start)
        s["energy"] = min(1., s["energy"] + elapsed * energy_rate(s["posture"], "sleep"))
        s["time"] = now
    world.persist()
    service.sleep_compute = dict(status="checking", summary="Checking SenseNova")
    service.sleep_changed.set()
    return sleeping


def status(service, now=None):
    world = service.world
    with world.lock:
        now = time.time() if now is None else now
        night = window(world, now)
        sleeping = now < night["end"]
        recurring = getattr(world, "sleep_start", DEFAULT)
        overrides = _overrides(world)
        target = night if sleeping else _effective(_calendar_date(night["nextId"]),recurring,overrides)
        # Recurring preferences remain distinct from tonight's effective clock.
        effective = dict(night=target["id"],startLocal=_local(target["start"]),endLocal=_local(target["end"]),
                         startAt=target["start"],endAt=target["end"],
                         normalWakeLocal=_local(_bounds(_calendar_date(target["id"]),recurring)["end"]),
                         override=bool(target.get("override")))
        return dict(asleep=sleeping, start=recurring,
                    end=_bounds(_calendar_date(target["id"]),recurring)["endLabel"], timezone=ZONE.key,
                    nextTransition=night["end"] if sleeping else night["nextStart"],
                    effective=effective, override=_pending(overrides,now),
                    compute=getattr(service, "sleep_compute", {}),
                    tiktokStudy=getattr(service, "tiktok_study_status", None))


def set_start(service, spec, now=None):
    # Backward-compatible recurring edit, one-off edit/clear, or both in a
    # single transaction (e.g. restore a temporary recurring shift).
    if (not isinstance(spec,dict) or not spec or set(spec)-{"start","override"} or
            ("start" in spec and (not isinstance(spec["start"],str) or
             not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]",spec["start"])))):
        raise ValueError("Use HH:MM for recurring bedtime or a dated one-night override")
    world = service.world
    with world.lock, world.db:
        now = time.time() if now is None else now
        start = spec.get("start",world.sleep_start)
        original = _overrides(world)
        records = dict(original)
        if "override" in spec:
            # One pending override; completed dates remain historical so a
            # short night cannot re-enter the recurring interval after waking.
            records = {k:v for k,v in records.items() if v["endAt"]<=now}
            if spec["override"] is not None:
                record = _override(spec["override"],start,records,now)
                records[record["night"]] = record
        else:
            # Editing the recurring preference must not silently alter or
            # overlap an already selected one-night interval.
            for record in records.values():
                if record["endAt"]>now:
                    _validate_interval(record,start,records)
        world.tick(now)
        if start != world.sleep_start or records != original:
            world.sleep_start = world.s["sleepStart"] = start
            world.s["sleepOverrides"] = records
            sync(world, now, edited=True)
        return status(service, now)


def run(service):
    """Only the existing SenseNova supervisor can change leased compute."""
    import resident_sleep_compute
    world = service.world
    while not service.stop.is_set():
        with world.lock:
            service.sleep_changed.clear()
            now = time.time()
            night = window(world, now)
            sleeping = now < night["end"]
            generation = world.sleep_generation
        try:
            result = resident_sleep_compute.reconcile(service.data, sleeping, night["id"], now,
                                                      window_start=night["start"])
        except Exception as exc:
            result = dict(status="error", summary=f"SenseNova check failed ({type(exc).__name__}), retrying")
        with world.lock:
            if generation == world.sleep_generation:
                service.sleep_compute = result
        service.sleep_changed.wait(5)
