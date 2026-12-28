"""Measure a running Room service without altering goals or sending phone input.

Uses a separate owner camera, requests a matching pose, records only counters.
The native device screen and chat are read and immediately discarded. A
successful GET is not counted as a delivered message or an Android action.
"""
import concurrent.futures
import hashlib
import http.client
import json
from pathlib import Path
import secrets
import sqlite3
import time


def measure(data, port=18765, samples=6):
    auth = "Bearer " + (data / "owner.token").read_text().strip()
    viewer = secrets.token_hex(16)

    def request(path, controls=None):
        started = time.perf_counter()
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            conn.request("POST" if controls else "GET", "/api/"+path,
                         json.dumps(controls) if controls else None,
                         {"Authorization": auth, "Content-Type": "application/json"})
            r = conn.getresponse()
            body = r.read()
            stats = dict(status=r.status, ms=round((time.perf_counter()-started)*1000, 2))
            if path=="state" and r.status==200:
                s = json.loads(body)
                work = s.get("rendererWork") or {}
                fresh = (s.get("cameraMaterialFreshness") or {}).get("eye") or {}
                stats.update(action=s.get("action"), paused=s.get("paused"),
                             held=s.get("phoneHeld"), online=s.get("online"),
                             pending=(s.get("physicalWork") or {}).get("pending"),
                             work={k:v for k,v in work.items() if isinstance(v,(bool,int,float)) or k=="phase"},
                             eye={k:fresh.get(k) for k in ("pending","bodyClock","quiltSequence","acceptedAt")})
            if controls and body.startswith(b"\xff\xd8"):
                pose = json.loads(r.getheader("X-Observer-Pose","null"))
                stats.update(matched=bool(pose and pose[:4]==[controls[k] for k in ("yaw","pitch","zoom","aspect")]),
                             receipt=bool(json.loads(r.getheader("X-Accepted-Presentation","null"))))
            return stats
        except Exception as exc:
            return dict(error=type(exc).__name__,ms=round((time.perf_counter()-started)*1000,2))
        finally:
            conn.close()

    def camera(yaw):
        cmd = dict(lens="room",yaw=yaw,pitch=0,zoom=1,aspect=1,viewer=viewer,waitForFrame=True)
        started = time.perf_counter()
        count = 0
        while True:
            result = request("observer",cmd)
            count += 1
            if result.get("matched") or result.get("error") or time.perf_counter()-started>2.5:
                return dict(matched=result.get("matched",False),polls=count,
                            wallMs=round((time.perf_counter()-started)*1000,2),last=result)
            time.sleep(.08)

    def checkpoint():
        db = sqlite3.connect((data/"room.sqlite").as_uri()+"?mode=ro",uri=True)
        try:
            state = json.loads(db.execute("SELECT * FROM state WHERE rowid=1").fetchone()[1])
            goal = state.get("residentMind",{}).get("novaGoal") or {}
            a = state.get("activity") or {}
            models = db.execute("SELECT id,kind,model,status,elapsed,round(?-started,1) FROM model_calls ORDER BY id DESC LIMIT 5",
                                (time.time(),)).fetchall()
            return dict(goalRevision=goal.get("revision"),goalState=goal.get("state"),
                        operation=hashlib.sha256(str(a.get("id")).encode()).hexdigest()[:10] if a else None,
                        action=a.get("action"),elapsed=(a.get("physicalFrame") or {}).get("elapsed"),
                        grip=bool(state.get("fabricHold")),quilt=(state.get("quiltSurface") or {}).get("seq"),
                        wardrobe=bool(state.get("_wardrobeCheckpoint")),calls=models,
                        messages=db.execute("SELECT sender,count(*),max(id) FROM messages GROUP BY sender").fetchall())
        finally:
            db.close()

    results = dict(start=time.time(),before=checkpoint(),observations=[])
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        for i in range(samples):
            row = {k:pool.submit(request,k) for k in ("thread","screen.png","state")}
            row["observer"] = pool.submit(camera, .07 if i%2 else -.07)
            results["observations"].append({k:f.result() for k,f in row.items()})
            time.sleep(.25)
    results.update(after=checkpoint(),end=time.time())
    return results


if __name__=="__main__":
    print(json.dumps(measure(Path.home()/".local/share/biome-room/data"),separators=(",",":")))
