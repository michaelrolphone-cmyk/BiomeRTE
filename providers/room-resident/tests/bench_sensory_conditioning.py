"""Falsification fixture only, not a controller for the resident.

At the same motion phase two external loads require opposite corrections.
Fit next-state effects of independently randomized commands; the fitter
never receives an oracle action or an authored motor sequence. Compare on
distinct episodes. The sign is a synthetic sensory readout, not a claim
that the Room renderer provides tangential force.
"""
from pathlib import Path
import json
import math
import random
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import motor_net as nn


def packet(q,u,touch,valid):
    return [q,u,touch if valid else 0.,float(valid),0.,0.,0.,0.]


def run():
    rng=random.Random(415)
    def physics(q,u,disturbance):
        return .62*q+.81*u+.33*disturbance+rng.uniform(-.009,.009)
    train=[]
    for _ in range(500):
        q=rng.uniform(-.7,.7);u=rng.uniform(-.75,.75);disturbance=rng.choice([-1.,1.])
        y=physics(q,u,disturbance)
        train.append([.5,packet(q,u,disturbance,True),[y],1.])
        # Explicitly train the missing-modality baseline from partial views.
        train.append([.5,packet(q,u,0.,False),[y],1.])
    net=nn.train(train)
    candidates=[i/30 for i in range(-24,25)]  # discretization of test action domain, not a task primitive
    def learned(q,readout,valid):
        return min(candidates,key=lambda u:nn.predict(net,.5,packet(q,u,readout,valid))[0]**2+.0008*u*u)
    totals={k:[] for k in ("phaseOnly","stateOnly","touch","invertedTouch")}
    for _ in range(250):
        q=rng.uniform(-.52,.52);d=rng.choice([-1.,1.])
        eps=rng.uniform(-.009,.009)   # paired counterfactual comparison, same disturbance and noise
        for k,u in (("phaseOnly",0.),("stateOnly",learned(q,0.,False)),
                    ("touch",learned(q,d,True)),("invertedTouch",learned(q,-d,True))):
            totals[k].append((.62*q+.81*u+.33*d+eps)**2)
    rmse={k:math.sqrt(sum(v)/len(v)) for k,v in totals.items()}
    print(json.dumps(dict(seed=415,trainingTransitions=500,heldOutEpisodes=250,rmse=rmse,
                          oppositeActionsAtSamePhaseAndPose=[learned(0,-1,True),learned(0,1,True)])))
    assert rmse['touch'] < rmse['stateOnly'] and rmse['touch'] < rmse['invertedTouch']


if __name__=="__main__":run()
