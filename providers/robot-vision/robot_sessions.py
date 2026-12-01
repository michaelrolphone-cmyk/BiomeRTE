"""Robot-side custody of one persistent, provider-fenced controller lease."""
from contextlib import closing, contextmanager
import math
from pathlib import Path
import sqlite3
import time

from range_contracts import RANGE_OPERATIONS

CONTROL = "robot.session.control"
CONTRACT = CONTROL + ":1"
OWNED = frozenset(RANGE_OPERATIONS) - {"robot.world.places.list"}
LIFETIME_S = 7200
RENEW_S = 90


class RobotSessions:
    def __init__(self, state_dir):
        self.path = Path(state_dir) / "robot-session.sqlite"
        with closing(self.connect()) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS custody (
                slot INTEGER PRIMARY KEY CHECK(slot=1), lease TEXT NOT NULL,
                generation INTEGER NOT NULL, opened REAL NOT NULL, until REAL NOT NULL,
                closed INTEGER NOT NULL DEFAULT 0)""")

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

    def current(self, session_id, generation):
        with closing(self.connect()) as db:
            row = db.execute("SELECT * FROM custody WHERE slot=1").fetchone()
        return bool(self.live(row) and (row["lease"], row["generation"]) == (session_id, generation))

    @contextmanager
    def guard(self, session_id, generation):
        # Hold a shared snapshot for this bounded pulse/queue admission. The private
        # custody database uses SQLite's rollback journal so a competing generation
        # cannot commit its replacement while the admitted actuator send is running.
        with closing(self.connect()) as db:
            db.execute("BEGIN")
            row = db.execute("SELECT * FROM custody WHERE slot=1").fetchone()
            if not self.live(row) or (session_id, generation) != (row["lease"], row["generation"]):
                raise ValueError("robot_session_expired_or_superseded")
            yield time.monotonic() + max(0, row["until"] - time.time())

    @contextmanager
    def motion_guard(self, inputs):
        data = dict(inputs)
        lease = data.pop("session_id", None)
        generation = data.pop("generation", None)
        emergency = (data.get("mode"), data.get("action")) == ("stop", "none")
        with closing(self.connect()) as db:
            db.execute("BEGIN")
            row = db.execute("SELECT * FROM custody WHERE slot=1").fetchone()
            deadline = None
            if self.live(row):
                if (lease, generation) != (row["lease"], row["generation"]):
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
        with closing(self.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM custody WHERE slot=1").fetchone()
            same = row and (lease, generation) == (row["lease"], row["generation"])
            now = time.time()
            if issued > now + 2 or (command != "status" and issued + ttl <= now):
                raise ValueError("expired_session_intent")
            if row and same and issued < row["opened"]:
                raise ValueError("stale_session_intent")
            if command == "open":
                if not same:
                    if row and generation <= row["generation"]:
                        raise ValueError("stale_session_generation")
                    db.execute("INSERT OR REPLACE INTO custody VALUES(1,?,?,?,?,0)",
                               (lease, generation, issued, issued + ttl))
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
        if not isinstance(args, dict) or set(args) & {"session_id", "generation"}:
            raise ValueError("session_arguments_must_exclude_fence")
        args = dict(args, session_id=state["session_id"], generation=state["generation"])
        if command == "robot.motion.command":
            import robot_motion
            if command not in service.capabilities or args.get("mode") in {"routine", "gait"}:
                raise ValueError("session_requires_bounded_motion_step")
            if "steps" in args:
                if (args.get("mode") != "walk" or args.get("robot_id") != service.robot_identity["robot_id"]
                        or service.navigation is None or not isinstance(fence.get("operation_id"),str)
                        or set(args)-{"session_id","generation","robot_id","mode","action","steps",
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
