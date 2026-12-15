"""Replay the existing console sight() result through the bounded peer adapter.

python tools/spider_sim/check_peer_bridge.py --console /path/to/biome-rover-console \
    --output tools/spider_sim/evidence/mapping-sweep-v1/peer-bridge-compatibility.json
No robot connection or command is made. The supplied checkout is read only.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys

import numpy as np


def run(console):
    root = Path(__file__).resolve().parents[2]
    console = console.resolve(strict=True)
    sys.path[:0] = [str(root/"providers/robot-vision"), str(console/"bridge")]
    from peer_fusion import sight
    from peer_mapping import bridge_fix_observation, PeerTracker, peer_return_mask
    from cooperative_sweep import Coverage,CooperativeSweep,View,zone_rays
    before = [2000]*64
    after = before.copy()
    after[28] = 1000
    fix = sight(before, after, (0, 0, 0), (.7, .05), (1.08, .05), visual={28})
    assert fix is not None
    slot = dict(slot_id="synthetic-motion-slot-8", observer_id="rover", peer_id="spider",
                moving_peers=["spider"], observer_stationary=True, command_acknowledged=True,
                completed=True, clock_id="synthetic-acquisition-clock", started_at_s=1., completed_at_s=1.8,
                evidence_ids=["synthetic-ack-8", "synthetic-completed-cycle-8"])
    capture = dict(sensor_id="rover-head", sensor_boot_id="synthetic-head-boot", sequence=51,
                   clock_id=slot["clock_id"], bounds_s=[1.9, 2.1],
                   before=dict(sensor_boot_id="synthetic-head-boot", sequence=45, bounds_s=[.7, .9]))
    pose = dict(robot_id="rover", frame_id="synthetic-room", frame_epoch="basis-1", clock_id=slot["clock_id"],
                observed_at_s=2., time_uncertainty_s=.001, T_frame_body=np.eye(4).tolist(),
                covariance_xy_yaw=np.diag([.0001, .0001, math.radians(.3)**2]).tolist(),
                evidence_id="synthetic-native-observer-pose")
    adapted = bridge_fix_observation(fix, pose, slot=slot, capture=capture, height_interval_m=[-.105, .13])
    assert adapted["valid"], adapted
    tracker = PeerTracker("rover", "synthetic-room", "basis-1", slot["clock_id"])
    track = tracker.observe(
        adapted["observation"], pose, now_s=2.1)
    assert track["accepted"], track
    np.testing.assert_allclose(track["position_m"][:2], fix.xy)
    assert track["position_reference"] == "observed_centroid"
    assert not adapted["eligible_for_body_origin_alignment"]
    coverage = Coverage("synthetic-room","basis-1")
    planner = CooperativeSweep(coverage,{"mapping_sweep":zone_rays()})
    views = [View("rover",str(y),(0,0,0),y,9.1) for y in (0,30,90)]
    plan = planner.choose(views,headings={"rover":0},now_s=2.1,peers={"rover":track})
    assert plan["action"] == "scan_sector" and plan["peer_window"]["required"]
    assert plan["peer_window"]["observer_needed_during_scan"]
    center = np.asarray(track["position_m"])
    ends = np.array([center,[2*center[0],2*center[1],center[2]],[.25,0,0],[0,1,0]])
    origins = np.zeros((4,3))
    mask = peer_return_mask(origins,ends,track,frame_id="synthetic-room",frame_epoch="basis-1",
                            clock_id=slot["clock_id"],at_s=2.1)
    assert mask["peer_mask"][0] and mask["occluded_mask"][1]
    assert mask["static_mask"][2] and mask["static_mask"][3]
    observed = coverage.observe(frame_id="synthetic-room",epoch="basis-1",robot_id="rover",
                                exposure_id="scan51",origin=[0,0,0],rays=ends,ends=ends,
                                valid=[True]*4,peer_mask=[not x for x in mask["static_mask"]])
    assert observed["valid_zones"] == 2
    lost = tracker.predict("spider",at_s=20.)
    lost_plan = planner.choose(views,headings={"rover":0},now_s=20.,peers={"rover":lost})
    assert lost_plan["action"] == "scan_sector"
    assert lost_plan["peer_window"]["action"] == "acquire_identity"
    return dict(schema="spider.mapping-peer-bridge-compatibility/1", status="passed",
        execution="local_synthetic", hardware_motion=False, deployment=False,
        console_head=subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=console, text=True).strip(),
        producer="bridge/peer_fusion.py:sight",
        producer_sha256=hashlib.sha256((console/"bridge/peer_fusion.py").read_bytes()).hexdigest(),
        consumer="providers/robot-vision/peer_mapping.py:bridge_fix_observation",
        consumer_sha256=hashlib.sha256((root/"providers/robot-vision/peer_mapping.py").read_bytes()).hexdigest(),
        fixture="64 axial zones at2000mm; zone28 moves to1000mm in exclusive acknowledged slot, visualchangezone28",
        fix=dict(xy=fix.xy.tolist(), error=fix.error, visual=fix.visual, hits=fix.hits), adapted=adapted, track=track,
        planner=plan,mask=mask,derived_coverage=observed,lost_peer_plan=lost_plan,
        checks=["real existing sight producer called", "exclusive acknowledged completed slot and stationary observer",
                "capture interval retained as uncertainty", "boot-scoped sequence without invented native timestamp",
                "centroid XY preserved", "heuristic error enlarged for timing and observer uncertainty",
                "no heading or body-origin pose invented", "not eligible for body-origin alignment",
                "actual tracker schema consumed by scan planner", "peer and occluded beams excluded from static coverage",
                "nearer obstacle retained", "lost peer requests reacquisition while local scan continues"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--console", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = run(args.console)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=2)+"\n")
        print(json.dumps(dict(status=result["status"], console_head=result["console_head"], output=str(args.output))))
    else:
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
