"""Robot-side custody of one persistent, provider-fenced controller lease."""
from contextlib import closing, contextmanager
import json
import math
import re
from pathlib import Path
import sqlite3
import time

from range_contracts import RANGE_OPERATIONS

CONTROL = "robot.session.control"
CONTRACT = CONTROL + ":1"
OWNED = frozenset(RANGE_OPERATIONS) - {"robot.world.places.list"}
LIFETIME_S = 7200
RENEW_S = 90


def placement_key(token):
    if token is None:
        return None
    if (not isinstance(token, dict) or set(token) != {"service_id", "boot_epoch", "grant_generation"}
            or any(not isinstance(token[k], str) or not re.fullmatch(r"[A-Za-z0-9_.:/-]{1,96}", token[k])
                   for k in ("service_id", "boot_epoch")) or type(token["grant_generation"]) is not int
            or not 0 < token["grant_generation"] < 2**32):
        raise ValueError("invalid_controller_fence")
    return json.dumps(token, sort_keys=True, separators=(",", ":"))


def advance_placement(old, new):
    if old is None or old == new:
        return
    if new is None:
        raise ValueError("missing_controller_fence")
    before, after = json.loads(old), json.loads(new)
    if before["service_id"] == after["service_id"]:
        if before["boot_epoch"] == after["boot_epoch"]:
            if after["grant_generation"] > before["grant_generation"]:
                return
        else:
            previous = before["boot_epoch"].rpartition("-")[2]
            current = after["boot_epoch"].rpartition("-")[2]
            if previous.isdigit() and current.isdigit() and int(current) > int(previous):
                return
    raise ValueError("superseded_controller_fence")


class RobotSessions:
    def __init__(self, state_dir):
        self.path = Path(state_dir) / "robot-session.sqlite"
        with closing(self.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS custody (
                slot INTEGER PRIMARY KEY CHECK(slot=1), lease TEXT NOT NULL,
                generation INTEGER NOT NULL, opened REAL NOT NULL, until REAL NOT NULL,
                closed INTEGER NOT NULL DEFAULT 0)""")
            if "controller_fence" not in {row["name"] for row in db.execute("PRAGMA table_info(custody)")}:
                db.execute("ALTER TABLE custody ADD COLUMN controller_fence TEXT")
            db.execute("CREATE TABLE IF NOT EXISTS placement (slot INTEGER PRIMARY KEY CHECK(slot=1), fence TEXT NOT NULL)")
            db.commit()


    def connect(self):
        db = sqlite3.connect(str(self.path), timeout=1, isolation_level=None)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def live(row):
        return row and not row["closed"] and row["opened"] <= time.time() < row["until"]

    def occupancy(self):
        with closing(self.connect()) as db:
            row = db.execute("SELECT * FROM custody WHERE slot=1").fetchone()
        return {"session": "held_by", "held_by": row["lease"]} if self.live(row) else {"session": "free"}

    def current(self, session_id, generation, controller_fence=None):
        with closing(self.connect()) as db:
            row = db.execute("SELECT * FROM custody WHERE slot=1").fetchone()
        return bool(self.live(row) and (row["lease"], row["generation"]) == (session_id, generation)
                    and row["controller_fence"] == placement_key(controller_fence))

    @contextmanager
    def guard(self, session_id, generation, controller_fence=None):
        # Hold a shared snapshot for this bounded pulse/queue admission. The private
        # custody database uses SQLite's rollback journal so a competing generation
        # cannot commit its replacement while the admitted actuator send is running.
        with closing(self.connect()) as db:
            db.execute("BEGIN")
            row = db.execute("SELECT * FROM custody WHERE slot=1").fetchone()
            if (not self.live(row) or (session_id, generation) != (row["lease"], row["generation"])
                    or row["controller_fence"] != placement_key(controller_fence)):
                raise ValueError("robot_session_expired_or_superseded")
            yield time.monotonic() + max(0, row["until"] - time.time())

    def observe_placement(self, token):
        # Even an empty authenticated poll can supersede an already running walk.
        # Persist its floor before any restored or queued command can be sent.
        placement = placement_key(token)
        with closing(self.connect()) as db:
            row = db.execute("SELECT fence FROM placement WHERE slot=1").fetchone()
            if row and row[0] == placement:
                return
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT fence FROM placement WHERE slot=1").fetchone()
            previous = row[0] if row else None
            advance_placement(previous, placement)
            if previous != placement:
                db.execute("INSERT OR REPLACE INTO placement VALUES(1,?)", (placement,))
                db.execute("UPDATE custody SET controller_fence=?", (placement,))
            db.commit()

    def placement_current(self, token):
        if token is None:
            return False
        expected = placement_key(token)
        with closing(self.connect()) as db:
            row = db.execute("SELECT fence FROM placement WHERE slot=1").fetchone()
        return bool(row and row[0] == expected)

    @contextmanager
    def motion_guard(self, inputs):
        data = dict(inputs)
        lease = data.pop("session_id", None)
        generation = data.pop("generation", None)
        placement = placement_key(data.get("controller_fence"))
        emergency = (data.get("mode"), data.get("action")) == ("stop", "none")
        if placement is not None and lease is None and generation is None and not emergency:
            self.observe_placement(data["controller_fence"])
        with closing(self.connect()) as db:
            db.execute("BEGIN")
            row = db.execute("SELECT * FROM custody WHERE slot=1").fetchone()
            deadline = None
            highest = db.execute("SELECT fence FROM placement WHERE slot=1").fetchone()
            if not emergency and (highest[0] if highest else None) != placement:
                raise ValueError("superseded_controller_fence")
            if self.live(row):
                if ((lease, generation) != (row["lease"], row["generation"]) or row["controller_fence"] != placement):
                    if not emergency or lease is not None:
                        raise ValueError("robot_session_held")
                else:
                    deadline = time.monotonic() + max(0, row["until"] - time.time())
            elif (lease is not None or generation is not None) and not emergency:
                raise ValueError("robot_session_expired_or_superseded")
            yield data, deadline

    def allow_motion(self, inputs):
        with self.motion_guard(inputs) as (data, deadline):
            return data

    def apply(self, request, fence):
        command = request.get("action")
        lease, generation, issued = fence["lease"], fence["generation"], fence["created_at"]
        if (not isinstance(lease, str) or not lease or type(generation) is not int or generation <= 0
                or type(issued) not in (int, float) or not math.isfinite(issued)):
            raise ValueError("verified_session_action_required")
        ttl = request.get("ttl_s", RENEW_S)
        if type(ttl) is not int or not 1 <= ttl <= RENEW_S:
            raise ValueError("session_renewal_ttl_out_of_range")
        placement = placement_key(fence.get("controller_fence"))
        with closing(self.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            high = db.execute("SELECT fence FROM placement WHERE slot=1").fetchone()
            previous = high[0] if high else None
            advance_placement(previous, placement)
            if previous != placement:
                db.execute("INSERT OR REPLACE INTO placement VALUES(1,?)", (placement,))
                # A restored lease can keep its ID and generation. Existing runs
                # still hold their old placement and will fail their next guard.
                db.execute("UPDATE custody SET controller_fence=?,closed=CASE WHEN lease=? AND generation=? "
                           "THEN closed ELSE 1 END", (placement, lease, generation))
                db.commit()  # An invalid action cannot roll back an observed newer placement.
                db.execute("BEGIN IMMEDIATE")
                if db.execute("SELECT fence FROM placement WHERE slot=1").fetchone()[0] != placement:
                    raise ValueError("superseded_controller_fence")
            row = db.execute("SELECT * FROM custody WHERE slot=1").fetchone()
            same = row and (lease, generation) == (row["lease"], row["generation"])
            now = time.time()
            if issued > now + 2 or (command != "status" and issued + ttl <= now):
                raise ValueError("expired_session_intent")
            if row and same and issued < row["opened"]:
                raise ValueError("stale_session_intent")
            if command == "open":
                if not same:
                    if row and generation <= row["generation"] and previous == placement:
                        raise ValueError("stale_session_generation")
                    db.execute("INSERT OR REPLACE INTO custody VALUES(1,?,?,?,?,0,?)",
                               (lease, generation, issued, issued + ttl, placement))
                elif not self.live(row):
                    raise ValueError("session_requires_new_grant")
            elif not same:
                raise ValueError("session_identity_mismatch")
            elif command == "renew":
                if not self.live(row):
                    raise ValueError("session_requires_new_grant")
                db.execute("UPDATE custody SET until=max(until,min(opened+?,?)) WHERE slot=1",
                           (LIFETIME_S, issued+ttl))
            elif command == "close":
                db.execute("UPDATE custody SET closed=1 WHERE slot=1")
            elif command != "status" and not self.live(row):
                raise ValueError("robot_session_expired_or_superseded")
            row = db.execute("SELECT * FROM custody WHERE slot=1").fetchone()
            db.commit()
        return {"session_id": lease, "generation": generation, "expires_at": row["until"],
                "state": "released" if row["closed"] else "active" if self.live(row) else "suspended"}

    def query(self, service, request, fence):
        state = self.apply(request, fence)
        command = request["action"]
        if command in {"open", "renew", "close", "status"}:
            return state
        if command not in OWNED | {"robot.motion.command"}:
            raise ValueError("unsupported_session_command")
        args = request.get("arguments", {})
        if not isinstance(args, dict) or set(args) & {"session_id", "generation", "controller_fence"}:
            raise ValueError("session_arguments_must_exclude_fence")
        args = dict(args, session_id=state["session_id"], generation=state["generation"])
        if fence.get("controller_fence") is not None:
            args["controller_fence"] = fence["controller_fence"]
        if command == "robot.motion.command":
            import robot_motion
            if command not in service.capabilities or args.get("mode") in {"routine", "gait"}:
                raise ValueError("session_requires_bounded_motion_step")
            if "steps" in args:
                if (args.get("mode") != "walk" or args.get("robot_id") != service.robot_identity["robot_id"]
                        or service.navigation is None or not isinstance(fence.get("operation_id"),str)
                        or set(args)-{"session_id","generation","controller_fence","robot_id","mode","action","steps",
                                      "max_duration_s","max_distance_m","bounds","stop_on"}):
                    raise ValueError("invalid_counted_walk")
                allowed = service.robot_definition.get("control",{}).get("modes",{}).get("walk",[])
                if args.get("action") not in allowed or type(args["steps"]) is not int or not 1 <= args["steps"] <= 100:
                    raise ValueError("invalid_counted_walk")
                budget = args.get("max_duration_s", min(600, args["steps"]*10+5))
                if type(budget) not in (int,float) or not math.isfinite(budget) or not 0 < budget <= 600:
                    raise ValueError("invalid_walk_duration")
                return service.navigation.query("robot.motion.walk_steps",
                    dict(args, max_duration_s=budget), operation_id=fence["operation_id"],
                    expires_at=fence["created_at"] + budget)
            # Enforce intent age at the actuator. A late RPC cannot energize it.
            left = min(.4 + fence["created_at"] - time.time(), state["expires_at"] - time.time())
            if left <= 0:
                raise ValueError("expired_motion_intent")
            return robot_motion.request(service, command, args, time.monotonic() + left)
        return service.navigation.query(command, args)
