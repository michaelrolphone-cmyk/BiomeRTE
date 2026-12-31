"""Render exact frozen neutral packets through Mac fallback and verify custody."""
import json,tempfile,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import remote_cycles as rc
from test_remote_cycles import packet,recording
with tempfile.TemporaryDirectory() as t:
    root=Path(t);folder=root/"ray-packets";folder.mkdir()
    src=recording();replay,plan=rc.clip_plan(src,dict(frames=2,raySamples=2,rayQuality="photo",useControls=True))
    rc.save_json(folder/"plan.json",plan)
    for i in range(plan["frames"]):(folder/f"{i}.bin").write_bytes(packet(i))
    before=dict(recordingDigest=rc.object_digest(replay),planDigest=rc.object_digest(plan),
                packets=[rc.packet_record(folder/f"{i}.bin",i) for i in range(plan["frames"])])
    rc.save_json(folder/"frozen.json",before)
    result=rc.render_local(root,root,lambda:None,quality="photo",samples=2)
    assert result["render"]["device"]=="CPU"
    assert result["render"]["samples"]==2
    assert result["render"]["quality"]=="photo"
    assert result["render"]["maxBounces"]==6
    assert len(result["frames"])==2
    assert all("depthSha256" in f and "poseSha256" in f for f in result["frames"])
    assert rc.validate_packets(folder)==before
    assert (root/"source/prepared.json").exists()
    try:rc.render_local(root,root,lambda:None)
    except ValueError as error:assert "different frozen ray profile" in str(error)
    else:raise AssertionError("Existing frames were relabeled under another profile")
    print("Neutral frozen geometry -> real Cycles -> validated RGB+depth+pose sources passed",flush=True)
    second=root/"scaled";second.mkdir();folder=second/"ray-packets";folder.mkdir()
    replay,plan=rc.clip_plan(recording(),dict(frames=2,rayWidth=128,rayHeight=96,raySamples=32,rayQuality="photo",useControls=True))
    rc.save_json(folder/"plan.json",plan)
    for i in range(plan["frames"]):(folder/f"{i}.bin").write_bytes(packet(i,128,96))
    frozen=dict(recordingDigest=rc.object_digest(replay),planDigest=rc.object_digest(plan),
                packets=[rc.packet_record(folder/f"{i}.bin",i) for i in range(plan["frames"])])
    rc.save_json(folder/"frozen.json",frozen)
    local=rc.render_local(root,second,lambda:None)
    assert local["render"]["resolution"]==[64,48] and local["render"]["samples"]==8
    assert local["render"]["quality"]=="video" and local["render"]["maxBounces"]==5
    controls=json.loads((second/"ray-local/controls/000000.pose.json").read_text())
    assert controls["joints"]["NeutralPoint"]["pixel"]==[32,24]
    assert rc.validate_packets(folder)==frozen
    print("High-resolution packets fall back to recorded Mac dimensions/samples with actual rescaled controls",flush=True)
