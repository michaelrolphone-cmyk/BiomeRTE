"""Measure a fixed refusal history at the resident choice boundary. No native inference.

Use this same file in each tree with PYTHONPATH=.:tests:android. The provider
selects a measured control deliberately. That is a test of availability, never
a prediction about SenseNova or a claim of a completed goal.
"""
from hashlib import sha256
import json
from test_resident_nova_feedback import Delegation
import resident_nova as nova


def size_bytes(value):
    return json.dumps(value, separators=(',',':'),ensure_ascii=False).encode()


def replay():
    f=Delegation()
    f.setUp()
    try:
        dest='org.example.archive'
        f.ui['apps'].append(dest)
        f.pair(f.ui)
        with f.w.lock, f.w.db:
            nova.apply(f.w,dict(goal='Consult a reference',objective='Reach the archive',targetPackage=dest),
                       {'novaGoal':f.view()},'source',f.now)
            goal=f.mind['novaGoal']
            origin=dict(goalId=goal['id'],goalRevision=goal['revision'],thoughtId='source')
            for _ in range(64):
                nova._notice(f.w,goal,origin,'Local admission did not dispatch',f.now,
                    dict(action='phone',target='tap',input=dict(x=250,y=350)),
                    reason_source='native operation admission')
            f.w.persist()
        started=f.choose('tap #')
        packet=dict(f.calls[-1])
        media=packet.pop('assets')
        choices=packet['questions']['choice_0']['criteria']
        episode=packet['state']['goalEpisode']
        cmd=f.pair(f.ui)
        return dict(assets=sha256(size_bytes(media)).hexdigest(), choices=sha256(size_bytes(choices)).hexdigest(),
                    choiceCount=len(choices),bytesWithoutAssets=len(size_bytes(packet)),
                    refusalCount=f.w.db.execute("SELECT count(*) FROM resident_experience_events WHERE "
                        "json_extract(body,'$.kind')='physical selection' AND json_extract(body,'$.executed')=0").fetchone()[0],
                    recentRows=len(goal['recent']),presentedRows=len(episode['steps']),
                    latest=episode.get('latestPhoneAttempt'),fixedSelection=started,
                    dispatched=cmd.get('input') if cmd else None)
    finally:
        f.doCleanups()


if __name__=='__main__':
    print(json.dumps(replay()))
