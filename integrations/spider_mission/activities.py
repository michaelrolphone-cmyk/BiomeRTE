"""Two deterministic Biome capability handlers. Host transports are attached at enrollment."""
import time

from . import policy


def owner_grant(document, owner, site):
    """Resolve only the unique owner-authored knowledge head in the enrolled site."""
    heads, revisions = document.get("heads", []), document.get("revisions", [])
    if len(heads) != 1 or len(revisions) != 1:
        return None
    rev = revisions[0]
    if (rev.get("rev") == heads[0] and rev.get("key") == "spider.mission.activation"
            and rev.get("type") == "robot_mission_activation" and rev.get("author") == owner
            and rev.get("writer", "").startswith(site + ":site:")):
        return rev
    return None


class Activities:
    def __init__(self, ledger, board, stream, read_grant, clock=time.time):
        self.ledger = ledger
        self.board = board
        self.stream = stream
        self.read_grant = read_grant
        self.clock = clock

    def authority(self, revision):
        """read_grant returns the single authenticated owner revision from this site."""
        grant = self.read_grant()
        if (not grant or grant.get("rev") != revision or grant["body"].get("enabled") is not True
                or grant["body"].get("robot_id") != "spider"):
            return None
        return grant["body"]

    def queue(self, operation_id, action, data):
        grant = self.authority(data["grant"])
        if action == "admit":
            return self.ledger.admit(data["event"], data["grant"], operation_id, self.board) if grant else {"admitted": False}
        turn = data["turn"]
        if turn["grant"] != data["grant"]:
            raise ValueError("grant and turn do not match")
        if action == "quarantine":
            self.ledger.quarantine(turn, data["outcome"])
            return {"state": "quarantined"}
        if action == "current":
            return {"current": bool(grant and self.ledger.current(turn, self.board))}
        if action == "reconcile":
            if not grant:
                return {"state": "retired"}
            return self.ledger.reconcile(turn, self.stream.original_effect)
        if action in ("criteria", "complete"):
            mission = self.ledger.mission_for_evidence(turn, data["outcome"])
            if not grant or not mission or not self.ledger.current(turn, self.board):
                return {"met": False, "witnessed": {}}
            witnessed = self.stream.criterion_receipts(turn, mission, data["outcome"]["evidence"])
            met = policy.criteria_met(mission, witnessed)
            if action == "complete":
                if not met or witnessed != data["witnessed"]:
                    raise ValueError("mission evidence changed before completion")
                self.board.complete(mission, witnessed, "spider-mission-" + turn["holder"])
            return {"met": met, "witnessed": witnessed}
        if action == "settle":
            if not grant:
                return {"continue": False, "state": "retired"}
            return self.ledger.settle(turn, data["outcome"])
        raise ValueError("unknown queue action")

    def observation(self, operation_id, action, data):
        if action == "checkpoint":
            m, receipt = data["measurement"], data["receipt"]
            if (not m["checkpoint_due"] or receipt.get("map_id") != m["local_map_id"] or
                    not receipt.get("checkpoint_id") or type(receipt.get("map_revision")) is not int):
                raise ValueError("checkpoint does not identify this local map")
            return dict(m, checkpoint_id=receipt["checkpoint_id"], local_revision=receipt["map_revision"])
        turn = data["turn"]
        grant = self.authority(turn["grant"])
        if not grant or not self.ledger.current(turn, self.board):
            raise ValueError("turn is no longer current")
        if action == "review":
            return policy.review(data["frame"], data["reply"])
        world = grant["world_id"]
        if action == "frame":
            page = data["world"]
            if page.get("map", {}).get("map_id") != world or data["bounds"] != grant["bounds"]:
                raise ValueError("world or bounds changed")
            frame = self.stream.snapshot(world, grant["bounds"], data["objective"])
            result = policy.prepare(frame, world, self.clock())
            result["planner_context"]["recent_turns"] = self.ledger.recent(turn)
            return result
        if action == "guard":
            if data["world_id"] != world or data["bounds"] != grant["bounds"] or data["grant"] != turn["grant"]:
                return {"allowed": False}
            latest = self.stream.snapshot(world, grant["bounds"], None)
            result = policy.guard(data["proposal"], latest, world, self.clock())
            if result["allowed"] and not self.ledger.reserve(turn, operation_id, data["session"], data["proposal"]):
                return {"allowed": False}
            return result
        if action == "measure":
            if data["world_id"] != world:
                raise ValueError("wrong measurement world")
            newest = self.stream.snapshot(world, grant["bounds"], data["objective"])
            return policy.measure(data["before"], newest, world, self.clock())
        raise ValueError("unknown observation action")
