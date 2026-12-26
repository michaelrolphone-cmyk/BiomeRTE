"""Room civil-time sleep, independent of owner control and the GPU supervisor."""
from datetime import datetime, timedelta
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


def window(world, now=None):
    """Most recently started night, including when it began yesterday."""
    now = time.time() if now is None else now
    day = datetime.fromtimestamp(now, ZONE).date()
    start = getattr(world, "sleep_start", DEFAULT)
    bounds = _bounds(day, start)
    if now < bounds["start"]:
        bounds = _bounds(day - DAY, start)
    return bounds.copy()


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
        return dict(asleep=sleeping, start=getattr(world, "sleep_start", DEFAULT),
                    end=night["endLabel"], timezone=ZONE.key,
                    nextTransition=night["end"] if sleeping else night["nextStart"],
                    compute=getattr(service, "sleep_compute", {}))


def set_start(service, spec, now=None):
    if (not isinstance(spec, dict) or set(spec) != {"start"} or not isinstance(spec["start"], str)
            or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", spec["start"])):
        raise ValueError("Use HH:MM for bedtime")
    world = service.world
    with world.lock, world.db:
        now = time.time() if now is None else now
        world.tick(now)
        if spec["start"] != world.sleep_start:
            world.sleep_start = world.s["sleepStart"] = spec["start"]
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
