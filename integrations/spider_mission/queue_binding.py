"""Activity handlers for the mission queue. The BPMN process owns all scheduling."""
from contextlib import closing, contextmanager
import json
import sqlite3

from .policy import PROJECT, criteria_met, select_mission


class RhizomeQueue:
    def __init__(self, call):
        # call(name, arguments) returns a decoded success or raises for errors.
        self.call = call

    def select(self):
        params = {"project": PROJECT, "status": "queue", "detail": "full", "limit": 25}
        rows, seen = [], set()
        while True:
            page = self.call("list_work", params)
            if not isinstance(page.get("items"), list) or page.get("oversized") or "nextCursor" not in page:
                raise ValueError("incomplete mission queue")
            rows.extend(page["items"])
            cursor = page["nextCursor"]
            if not cursor:
                break
            if cursor in seen:
                raise ValueError("repeated mission queue cursor")
            seen.add(cursor)
            params = dict(params, cursor=cursor)
        complete = set()
        for dep in {dep for row in rows for dep in row.get("dependencies", ())}:
            detail = self.call("list_work", {"taskId": dep, "detail": "compact"})
            if len(detail.get("items", ())) != 1 or detail["items"][0]["id"] != dep:
                raise ValueError("unresolved mission dependency")
            if detail["items"][0]["status"] == "completed":
                complete.add(dep)
        return select_mission(rows, complete)

    def complete(self, objective, witnessed, request_id):
        if not criteria_met(objective, witnessed):
            return False
        self.call("update_work", {"id": objective["id"], "revision": objective["revision"],
                  "requestId": request_id, "status": "completed", "step": "Mission criteria observed",
                  "next": "", "notes": (objective.get("instructions", "") + "\n\n" +
                                       "\n".join(c + " — " + witnessed[c] for c in objective["criteria"])).strip()})
        return True


def identity(mission):
    return (mission["id"], mission["revision"]) if mission else (None, None)


class TurnLedger:
    """One durable row per installation. A transport retry uses the original operation ID."""
    def __init__(self, path):
        self.path = path
        with closing(sqlite3.connect(path)) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS turn (
                slot INTEGER PRIMARY KEY CHECK (slot = 1), grant_id TEXT NOT NULL, number INTEGER NOT NULL,
                holder TEXT, mission TEXT, reservation TEXT, quarantine TEXT, recent TEXT DEFAULT '[]')""")

    @contextmanager
    def transaction(self):
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            yield db

    def provision(self, grant):
        """Explicit future enrollment only. Re-enrollment cannot clear an unresolved physical effect."""
        with self.transaction() as db:
            row = db.execute("SELECT * FROM turn WHERE slot=1").fetchone()
            if row and row["grant_id"] == grant:
                return
            if row and (row["holder"] or row["reservation"] or row["quarantine"]):
                raise ValueError("prior turn requires reconciliation")
            db.execute("INSERT OR REPLACE INTO turn (slot,grant_id,number) VALUES (1, ?, 0)", (grant,))

    @staticmethod
    def matches(row, turn):
        return (row is not None and not row["quarantine"] and row["holder"] is not None
                and (row["grant_id"], row["number"], row["holder"]) ==
                    (turn.get("grant"), turn.get("number"), turn.get("holder")))

    def admit(self, event, grant, operation_id, board):
        data = event.get("payload", {})
        if event.get("topic") != "user.spider.mission.turn" or data.get("grant") != grant or type(data.get("number")) is not int:
            return {"admitted": False}
        # Never hold a local transaction over a board read.
        mission = board.select()
        with self.transaction() as db:
            row = db.execute("SELECT * FROM turn WHERE slot=1").fetchone()
            if (not row or row["grant_id"] != grant or row["number"] != data["number"] or row["quarantine"]
                    or row["holder"] not in (None, operation_id)):
                return {"admitted": False}
            if row["holder"] is None:
                db.execute("UPDATE turn SET holder=?, mission=? WHERE slot=1", (operation_id, json.dumps(mission)))
            else:
                mission = json.loads(row["mission"])
        return {"admitted": True, "mode": "mission" if mission else "mapping", "mission": mission,
                "turn": {"grant": grant, "number": data["number"], "holder": operation_id}}

    def recent(self, turn):
        with self.transaction() as db:
            row = db.execute("SELECT * FROM turn WHERE slot=1").fetchone()
            return json.loads(row["recent"]) if self.matches(row, turn) else []

    def current(self, turn, board):
        mission = board.select()
        with self.transaction() as db:
            row = db.execute("SELECT * FROM turn WHERE slot=1").fetchone()
            return self.matches(row, turn) and identity(json.loads(row["mission"])) == identity(mission)

    def reserve(self, turn, operation_id, session, proposal):
        if (session.get("state") != "active" or not session.get("session_id")
                or type(session.get("generation")) is not int):
            return False
        reservation = json.dumps([operation_id, session["session_id"], session["generation"], proposal], sort_keys=True)
        with self.transaction() as db:
            row = db.execute("SELECT * FROM turn WHERE slot=1").fetchone()
            if not self.matches(row, turn) or row["reservation"] not in (None, reservation):
                return False
            db.execute("UPDATE turn SET reservation=? WHERE slot=1", (reservation,))
            return True

    def quarantine(self, turn, detail):
        with self.transaction() as db:
            row = db.execute("SELECT * FROM turn WHERE slot=1").fetchone()
            if self.matches(row, turn):
                db.execute("UPDATE turn SET quarantine=? WHERE slot=1", (json.dumps(detail),))

    def reconcile(self, turn, lookup):
        with self.transaction() as db:
            row = db.execute("SELECT * FROM turn WHERE slot=1").fetchone()
            if not row or (row["grant_id"], row["number"], row["holder"]) != (turn["grant"], turn["number"], turn["holder"]):
                return {"state": "retired"}
            detail, reservation = row["quarantine"], row["reservation"]
        if not detail:
            return {"state": "waiting"}
        # Recovery must correlate with this original reservation and independently confirm
        # a stopped robot. An idle sample by itself cannot identify a previous effect.
        proof = lookup(turn, json.loads(reservation) if reservation else None, json.loads(detail))
        if (not proof or proof.get("turn") != turn or proof.get("original_effect_resolved") is not True
                or proof.get("stopped") is not True or not proof.get("source_receipt")):
            return {"state": "waiting"}
        if reservation:
            _, session_id, generation, _ = json.loads(reservation)
            if (proof.get("session_id"), proof.get("generation")) != (session_id, generation):
                return {"state": "waiting"}
        with self.transaction() as db:
            cursor = db.execute("""UPDATE turn SET number=number+1, holder=NULL, mission=NULL,
                reservation=NULL, quarantine=NULL WHERE slot=1 AND grant_id=? AND number=? AND holder=?
                AND quarantine=? AND reservation IS ?""",
                                (turn["grant"], turn["number"], turn["holder"], detail, reservation))
            if not cursor.rowcount:
                return {"state": "retired"}
        return {"state": "resolved", "successor": {"grant": turn["grant"], "number": turn["number"] + 1}}

    def mission_for_evidence(self, turn, outcome):
        with self.transaction() as db:
            row = db.execute("SELECT * FROM turn WHERE slot=1").fetchone()
            if not self.matches(row, turn) or outcome.get("state") != "observed":
                return None
            if row["reservation"] and not verified_stop(outcome.get("evidence", {}).get("gait", {}), json.loads(row["reservation"])):
                return None
            return json.loads(row["mission"])

    def settle(self, turn, outcome):
        with self.transaction() as db:
            row = db.execute("SELECT * FROM turn WHERE slot=1").fetchone()
            if not self.matches(row, turn):
                # A crash after advancing, before replying, returns the identical successor only.
                if (row and row["grant_id"] == turn["grant"] and row["number"] == turn["number"] + 1
                        and row["holder"] is None and not row["quarantine"]):
                    return {"continue": True, "successor": {"grant": turn["grant"], "number": row["number"]}}
                return {"continue": False, "state": "retired"}
            if row["reservation"] and not verified_stop(outcome.get("evidence", {}).get("gait", {}), json.loads(row["reservation"])):
                db.execute("UPDATE turn SET quarantine=? WHERE slot=1", (json.dumps(outcome),))
                return {"continue": False, "state": "quarantined"}
            number = turn["number"] + 1
            recent = json.loads(row["recent"])
            measurement = outcome.get("evidence", {}).get("measurement", {})
            proposal = json.loads(row["reservation"])[3]["candidate"] if row["reservation"] else {}
            recent.append({"target": proposal.get("target"), "direction": proposal.get("direction"),
                           "state": outcome["state"], "gains": measurement.get("gains", {}),
                           "world_id": measurement.get("world_id"), "frame_id": measurement.get("frame_id")})
            db.execute("UPDATE turn SET number=?, holder=NULL, mission=NULL, reservation=NULL, recent=? WHERE slot=1",
                       (number, json.dumps(recent[-8:])))
            return {"continue": True, "successor": {"grant": turn["grant"], "number": number}}


def verified_stop(gait, reservation):
    receipt = gait.get("receipt", {})
    _, session_id, generation, proposal = reservation
    return (receipt.get("session_id") == session_id and receipt.get("generation") == generation
            and receipt.get("action") == proposal["candidate"]["direction"] and gait.get("state") == "verified" and receipt.get("state") == "finished"
            and receipt.get("completed_steps") == 1 and receipt.get("stop_delivery") == "observed_gait_stopped"
            and bool(receipt.get("run_id")))
