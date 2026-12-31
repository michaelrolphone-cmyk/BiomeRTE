# Physical continuity and contact qualification

## What the recorded operation establishes

At about 09:42–09:46 Boise on December 27, 2026 the native log for
`d9310bcba22341719ac8561213170b6b` records six solved samples, then a failed
`grasp_fabric` on the quilt with “Measured fabric contact: missed”. There is
no return walk in the operation. The measured pelvis advanced and crouched.
It is a moving joint, so assigning its coordinates to the world root would
introduce another discontinuity.

| Completion | Pelvis x, y, z (m) | Left foot x, y, z (m) | Right foot x, y, z (m) | Right pad gap (mm) |
| --- | --- | --- | --- | --- |
| 9.02% | .216, .739, .639 | .206, .060, .740 | .227, .060, .531 | 51.7 |
| 19.62% | .117, .706, .533 | .197, .060, .767 | .031, .061, .290 | 51.7 |
| 38.76% | −.355, .737, .074 | −.439, .060, .102 | −.209, .129, .038 | 51.7 |
| 48.64% | −.563, .713, −.197 | −.480, .083, .059 | −.605, .060, −.375 | 51.7 |
| 73.26% | −.990, .927, −.630 | −1.099, .248, −.647 | −.891, .248, −.615 | 51.7 |
| 90.95% | −1.077, .416, −.530 | −1.096, .248, −.658 | −.894, .248, −.604 | 22.2 |

The enrolled rig was loaded separately on the Mac with its native Mechanics
constructor. The two arm links in the authored frame measured .2328 and
.2136 m on both sides. After the resident scale transform, the recorded
upper arm, forearm, thigh and shin lengths were .207206, .190117, .367417
and .318285 m on both sides, with variation below 1e−15 m. At the last
sample the right wrist was (−.871, .149, −.945) m. The thumb and first
finger probe radii were 8.758 and 7.092 mm. Their separation alone cannot
establish contact with a moving material point.

The incident account places the quilt center at (−1.1845, .371, −1.123) m
with 49 mattress and 17 floor nodes before, then (−.2525, .466, .061) m
with zero mattress and eight resident nodes. A node touching skin says
nothing about a pinch. The largest gap in the retained trajectory is
1.030893 s. No complete pre-action sheet, velocity field, final pose,
continuous garment surface or synchronized force history was recovered
from those rows. Dispatch and result events 3795–3796 cannot fill those
gaps. The historical displacement cannot be attributed to a specific
sweep, ordinary contact or an erroneous constraint from this evidence.

## Controlled reproductions

The deployed `world.py` SHA-256 was
`6322f773bdcadb24054418893efab1c1472b5ac74409d0de2e2ada51a2f7e69b`,
matching the initial PR snapshot `09187e8763a8d23bd0d9dad49ea7fd6d7167440f`.
The deployed renderer and fabric helpers differed from the development
branch. The solver comparison below used the PR sources at
`133c6e50d68497f08386d4cda93bcc286add74ca` and the repair. These runs
do not reconstruct every instruction the live process executed.

**World failure.** The failure path skipped the motion reducer while
retaining renderer-owned geometry. A resident dispatch from x=.2165,
z=.635 at illustrative UV (.90, .79) and an injected missed receipt
produced the following values on the authored sheet. Different approach
plans make the completed distances different. Compare each endpoint to
its own immediately preceding sample.

| State | Sampled root x, z (m) | Persisted x, z (m) | Distance retained (m) | Jump on failure (m) |
| --- | --- | --- | --- | --- |
| Previous | −.862466, .056818 | .2165, .635 | 0 | 1.224117 |
| Repaired | −.456776, .220041 | −.456776, .220041 | .790880 | 0 |

**Isolated solver.** The replay uses the six actual joint sets, pad probes,
saved object poses, the bedroom and unmodified elapsed intervals. It
starts at the authored sheet center (−1.880, .379, −.867) m. It applies
no grip and introduces no interpolated human motion between observations.
The controller still performs its own fixed-step catch-up. The final
control either holds the last pose, substitutes the first pose in one
step, or tags that same substitution as a new epoch. The substitution
is an intentionally impossible test input.

| Observation | Previous total J | Repaired total J | Interpretation |
| --- | ---: | ---: | --- |
| Sample 4 | 10.696189 | 10.696189 | Last common state before overlap |
| Sample 5 | 37.748033 | 10.696189 | Trial rejected, 8 prior resident nodes |
| Sample 6 | 18630.857324 | 10.696189 | Trial rejected, 32 prior resident nodes |
| Four more steps holding crouch | 359843.553519 | 10.696189 | Repaired solver still rejects the overlap |
| Four steps after proxy return | 28723.853894 | 10.694363 | Repaired ordinary and epoch-tagged jumps agree |

At sample 6 the previous solver exposed a center of (−1.805, .430,
−.873) m, kinetic energy 2.460343 J and momentum magnitude 1.333 N·s.
The repaired solver kept (−1.878, .358, −.891) m, .000791 J and .00603 N·s.
No grip occurred. The large previous values include rejected numerical
trials. They are invalid as measurements of real mechanical work. The
first divergence preceded the artificial return. Neither control
reproduced the reported final center. Restoring a refused trial protects
the sheet but does not resolve the deep overlap seen with sparse poses.

**Isolated sweep.** A 240 mm continuous wrist crossing after a missed grip
imparted .02656 N·s horizontal momentum, moved a free jersey patch up to
228.08 mm and reported a .34764 J solver work bound. Changing only
continuity evidence (epoch, actor, inconsistent odometry or time gap)
eliminated the synthetic crossing. All three values were zero in those
controls. The work bound is an upper bound, not a force transducer.

## State and interfaces

- The action owns a fixed trajectory origin. The active checkpoint stores
  elapsed time and solved local body transforms under an operation ID,
  epoch and monotone clock. The world samples the admitted trajectory at
  that time on interruption, commits the completed phase prefix, and
  reports the task outcome separately. A missing renderer frame is
  labeled as trajectory-only evidence. Analytic motion is still used for
  the room root. The solver owns material poses and histories.
- Failed native movement retains the solved body pose into idle. Subsequent
  movement blends from that pose. Restart and explicit owner changes break
  sweep continuity. An owner relocation drops unsupported grips. The
  wardrobe, cut pieces, quilt and renderer share the epoch convention.
  Renderer silence cannot be converted into a fast sweep or a successful
  grasp. New textile actions archive coupled before and after boundaries
  in the existing SQLite transaction. The raw records stay local.
- Reach planning uses articulated link and stance estimates, measured
  geometry when available, room fixtures, supports and path clearance.
  `in-place`, `planned`, `posture-limited`, `obstructed` and `unreachable`
  have distinct meanings. Planning never establishes a hold.
- The enrolled service enables measured rigid contact. Closure and loaded
  transfers require fresh phase-specific observations of the solved tips.
  Switches require touch, phone mounting checks case and cradle, grooming
  needs measured overlap. Interrupted carried objects keep translational
  velocity. Existing offline trajectory-only worlds are available for
  planning and older tests, and cannot qualify native contact.
- Textile pinches use both measured radii, the moving material point and
  opposed contact. The controllers check structural barriers, opening,
  loss and slip. A new quilt support claim is also checked against the
  transmitted mesh and arm before persistence. Projected task histories
  include motion, diagnostic distances, partial effects and the type of
  evidence. A failed task can still have measured displacement.
- Shared solver changes preserve the accepted particle positions,
  velocities, strain, constraint history and tactile state on rejected
  steps. The renderer, skeleton and world still communicate asynchronously.
  A shared clock and boundary checks do not provide atomic rollback of
  every already displayed skeletal frame.

## How to reproduce

Run from `providers/room-resident` with the project's Node dependencies
installed. For the old world control run the following in a separate
checkout of the comparison revision, then repeat on this revision.

```sh
python3 - <<'PY'
import math, tempfile, world
with tempfile.TemporaryDirectory() as d:
    w=world.World(d+'/experiment.db',100,silk=True)
    s=w.s
    s.update(x=.2165,z=.635)
    w.begin(dict(action='grasp_fabric',target='quilt',point=[.9,.79],hand='right'),100,resident=True)
    a=s['activity']
    end=100+a['duration']
    p=world.sample(s,end)
    a['fabricReceipt']=dict(ok=False,outcome='missed')
    w.tick(end+.01)
    print([(p[k],s[k]) for k in ('x','z','distance')],math.hypot(s['x']-p['x'],s['z']-p['z']))
    w.db.close()
PY
```

Use a private offline SQLite backup with its WAL contents. Set
`ROOM_BACKUP` to its path and `SOURCE` to the comparison checkout's
room directory, with the Node dependencies available in both checkouts.
The replay reads the backup in read-only mode and outputs JSON. It
identifies when only the reference drape was available.

```sh
op=d9310bcba22341719ac8561213170b6b
python3 tests/replay_measured_motion.py "$ROOM_BACKUP" "$op"
for src in "$SOURCE" .; do
  for mode in retain rewind rebase; do
    python3 tests/replay_measured_motion.py "$ROOM_BACKUP" "$op" --source "$src" --mode "$mode"
  done
done
PYTHONPATH=.:tests python -B -m unittest test_motion_continuity test_reach_planning test_rigid_contact test_grasp test_world.Geometry test_room_fabric test_room_fabric_feedback test_textiles test_hair_tool test_owner_character_location test_owner_garment_return test_direct_articulation test_native_motion_learning test_motor_retention test_resident_sensorimotor test_sensenova_episode test_motion_practice test_procedural_memory test_motor_catalog test_motion_observer test_motion_catalog_live
node --test tests/{physical-continuity,rigid-groom-contact,textile*,wardrobe*,garment-contact,lower-ring-contact,paired-branch-contact,tug-contact}.test.mjs
```

## Qualification still needed

The saved trajectory checks bone lengths and sampled foot positions only.
Full joint-limit, support and body sweep checks across missing frames
remain unverified. The corrected controller still needs an isolated,
full-rate run with the enrolled package. Rigid handles, finger pads and
furniture use geometric proxies. Loaded rigid observations are spaced up
to 50 ms apart. Drops have no general rotational impact solver. Numerical
rejection is observable and can prevent an interaction from completing.
No claim of universal nonpenetration follows from these tests.

A 22.192 mm sampled gap exceeds the observed radius sum plus .5 mm
cloth thickness by 5.842 mm. The thin article needs a closer physical
pose than this sample. Further digit calibration must measure the real
joint motion on the enrolled rig. The 20 mm quilt has a different contact
envelope. Avoid enlarging probes or granting a grip by intent. Future
qualification should include an uninterrupted recording of the starting
sheet and constraints, hand and root motion, garment surfaces, accepted
substeps, impulses and final skin contact. No live installation was made.
