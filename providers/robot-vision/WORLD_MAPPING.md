# Continuous environment mapping

The world identity survives process restarts, checkpoint saves and local tracking loss.
Native map IDs are submap identities, not replacement environments.

A lost camera first attempts native visual relocalization without deleting the initialized
map or additions made since checkpoint load. Five distinct textured recovery observations
with failed localization allow the background world worker to checkpoint the prior submap
and initialize local mapping in an unknown area. A dark or featureless frame never triggers
this transition. The old geometry and checkpoint remain intact.

New local coordinates are explicitly unlocalized. They are joined to the world only after
mutual distinctive ORB correspondences pass 3D Sim(3) RANSAC: at least 20 inliers, 70% support,
a 2%-of-scene-extent residual bound and observations from at least 3 keyframes on both sides.
Collinear, repetitive, contradictory or insufficient matches remain unlocalized.
Local optimization invalidates affected links until refitted against current checkpoint
geometry. The world pose remains unavailable for an unlocalized submap.

Read robot.world.read:1 for the persistent environment. It returns the same
paged map/entities envelope, namespaced source IDs, verified world coordinates, and a
separate unlocalized_submaps list. A normal read remains the native active submap for
existing coherent camera/map consumers. World cursors pin source revisions and transforms
and are integrity-protected. Unknown submaps can be read using their map_id in native
coordinates; they must not be drawn over the world origin.

world.sqlite3 stores membership, transforms and match evidence only. It does not store
images, native maps or copies of checkpoint packages. Existing current-and-rollback
checkpoint retention stays in effect. Map geometry continues to follow native validity and
bundle adjustment; an append-only collection of rejected landmarks is not a reconstruction.

Startup imports existing map/checkpoint identities into the world index. This retains old
disconnected mapping attempts without pretending they share a coordinate frame. Historical
map association does not establish geometric alignment; that still requires verified matches.

## Shared rooms for the driving rover and spider

In the Rover GUI, **World** opens the same room for either robot. The surveyed bedroom uses
the measured room axes (east, north and up). Each robot keeps its original captures. A
surveyed-start anchor or an independently verified geometric match places a local scan
in World. Until placement succeeds, **Local** still opens the scan in its recorded frame.

For a new space without a survey, select a captured submap and its recorded native revision
as the room origin. Run the enrollment command from this directory on the mapping host,
using the two existing provider state directories and a separate manifest for the new room.

```sh
python configure_shared_space.py --state "$rover_state" --state "$spider_state" \
  --manifest "$new_room_manifest" --space-id "$new_room_id" \
  --local-reference "$reference_robot" "$reference_source_world" "$reference_map" "$reference_revision"
```

The command previews enrollment. Add `--apply` during the providers' normal stopped-service
configuration window, then start both providers. The reference frame has its forward, left
and up axes at the chosen scan origin. Other captures enter this room after their measured
surfaces align with independent room observations and held-out points confirm the fit.
A scan with too little overlap stays available in Local. Use the original room manifest to
return the providers to an already enrolled room.

## Offline video producer handoff

Producer imports `WorldImportQueue` from `world_import.py`. The single running
atlas owner consumes this durable queue on its background thread. Do not create
a second WorldAtlas writer: its landmark cache is process-local.

1. Decode/reconstruct in an isolated backend with validated video calibration.
   Keep reconstruction, cancellation and media outside the active rover session.
2. Only after successful reconstruction, use VisionStore at
   `<vision_state>/observations` to create ONE map with video provenance and its
   calibration ID. Apply the final native keyframe/sparse-point changes with
   `apply_map_update(map_id, expected_revision, changes)`. Do not open/activate it
   through VisionService, update runtime.json, or reset the rover backend.
3. Prepare/finalize ONE matching backend checkpoint using
   `prepare_checkpoint(map_id, metadata={..., "geometry_matches_backend_state": True})`
   and `finish_checkpoint(prepared, backend_artifact=<native package path>)`.
   The artifact must be only the isolated native SLAM package, never a parent
   observations/state/checkpoint directory. Preserve source PTS/frame IDs.
4. After the checkpoint is durable, submit exact immutable references:

   ```python
   from world_import import WorldImportQueue
   queue = WorldImportQueue(vision_state)
   queue.submit(import_id, map_id, checkpoint_id)
   receipt = queue.get(import_id)
   ```

An identical retry returns the same durable operation. Reusing import_id for a
new map/checkpoint fails. Poll get(): queued -> integrating -> completed/failed.
The completion receipt reports world_id, world_revision, map_id, checkpoint_id,
and alignment. Completed with alignment=unlocalized is a successful retained
import, not a failure. Alignment can improve later; consult world status then.
The owner rejects the active rover map and missing/superseded checkpoints.
A restart retries an integrating reference without creating another map/package.
The producer must persist and reuse its map/checkpoint IDs across job retries;
queue idempotency does not deduplicate maps a producer independently creates.
Cancel reconstruction before final publication. Once handed off, keep the
finished submap; cancellation must not erase accumulated world geometry.

The queue stores small references/receipts in world-imports.sqlite3, no images,
geometry or checkpoint clones. Frame delivery does not wait for import fitting.
Upload, job scheduling and UI are owned by the video-import worker.

## Metric LiDAR world

Set `mapping.backends` to `["lidar"]` for independent LiDAR ticks, or
`["camera","lidar"]` to keep the camera tracker and admit compatible metric
camera keyframe displacements. Profiles without this setting keep their
existing camera mapping behavior. A camera-free configuration can use the
following receiver declaration in place of a camera block.

```json
{
  "mapping": {
    "backends": ["lidar"],
    "sensor_source": {"source_id": "range-board", "capture_transport": "websocket_push"},
    "world_id": "house",
    "world_db": "/var/lib/biome/house/range.sqlite3",
    "resolution_m": 0.1
  }
}
```

Configure the authenticated sensor ingress for that receiver. Give all
contributing provider processes access to the same local SQLite database.
Each writes robot- and map-scoped keyframes. The first submap defines the
world origin. Other submaps need geometrically verified overlapping returns
or an identified survey anchor. A `mapping.survey_anchor` contains
`robot_id`, `map_id`, `world_id`, `T_world_submap`, `survey_revision`
and the witnessed `zero_id`. Configure a survey anchor only for its observed
submap origin.

The rig supplies optical LiDAR `T_robot_sensor` transforms with
`qualification` set to `measured`, `calibrated` or `validated`. Explicit
validated body transforms on a calibrated v1 mount also work. The graph
uses fresh mounted AHRS orientation increments and continuous cumulative
odometry. It reports a scan fit only when all three planar coordinates
are observable. Covariance is in x/y metres and yaw radians. Range pose,
occupancy and merge evidence use the independent range revision. Pass the
metric `world_id` through version 2 of `robot.world.read`,
`robot.world.status` or `robot.map.obstacles` in mixed-camera deployments.
Continue paginated reads with their revision-pinned cursor.

### Session-owned navigation

Use the persistent `robot.session.control:1` lease for
`robot.world.places.set_home`, `robot.navigate.to`,
`robot.navigate.return_home`, `robot.explore.start`, `robot.run.status`
and `robot.run.cancel`. Put operation fields in `arguments`.
The provider supplies session identity and generation. Place transforms
are in metres and tolerance uses `distance_m` and `yaw_rad`.

Navigation requires a measured body envelope and motion bounds in
`mapping.navigation`. Set `qualification` to `measured` and supply
`height_m`, `body_bottom_m`, `body_radius_m`, `stopping_distance_m`
and `speed_upper_m_s` from the individual robot's measurements.
The existing Spider transport supports short, expiring walk pulses.
For a wheeled robot, configure `mapping.navigation.drive` with
`contract: "device.outputs.stream:1"`, the exact paired output `resource`
and integer `masks` for `forward`, `turn_left` and `turn_right`.
Use masks validated on that drivetrain. For differential outputs, declare
`locomotion.output_pulses` by mask with measured `min_ms`, `max_ms`,
`delta_body_pose` and `covariance` for each supported pulse bucket.
Legacy six-channel Ackermann odometry reads measured drive distance and
turn-radius buckets. The paired server retains the existing stream lease.
On a Mac, `ROVER_NAVIGATION_STATE` selects the private vision state
directory, defaulting to the standard rover directory. A portable server
can set `navigation_state` to the same shared private directory on its host.
The local endpoint stamps each request with the remaining custody duration
and rejects manual nonzero commands while a robot session is held.
Default low-battery stopping needs fresh battery evidence from the
motion provider. The robot must remain localized and have observed free
cells throughout its swept envelope. A run's coverage is the percentage of
the requested horizontal bounding area with observed columns at body height.
Arrival and cancellation evidence are available from run status. A home
return records a fresh spider firmware origin, or a neutral applied rover
output followed by a model origin reset, before declaring arrival.

A configured `mapping.navigation.webhook` contains a public HTTPS `url`
and a Standard Webhooks `signing_key` in the owner-managed configuration.
The outbox delivers terminal `run.finished` and `run.fault` records with
stable event IDs, signatures and retries across restarts. Consumers can
deduplicate by `webhook-id`.

A counted Spider walk uses the same session with action `robot.motion.command`
and arguments such as `{"robot_id":"spider","mode":"walk","action":"forward","steps":10}`.
It returns a run ID. The native provider renews short walks while the robot
session, obstacle evidence and requested bounds permit motion. The actuator
must advertise `bounded_walk_cycles_v1` and report `completed_walk_cycles` in fresh
boot-scoped motion status. A step denotes one complete firmware gait cycle.
Each signed renewal carries the original absolute cycle target. At that boundary
the actuator returns to stand and reports `reached_walk_target`, including
when the provider is delayed. The terminal result includes
the observed number of cycles and stop evidence. Replaying the same controller
operation returns the original run.

### Spider room survey from the carpet mark

On the enrolled Mac, `~/.local/bin/spider-lidar-survey start REQUEST_ID` starts
a walking room survey when the owner has placed the spider on the carpet mark
facing the original direction. Use one ID per assignment. A retry returns the
same run. `status [REQUEST_ID]` shows the current phase, measured travel, last
localized XY, surveyed viewpoints and remaining exploration targets.
`stop [REQUEST_ID]` requests a stop. `preflight` reads the C3 and actuator state.
Powering up alone leaves the launcher idle.

For a carpet mark placed at the measured room's surveyed start and heading, run
`configure-world --surveyed-start` once and reload the spider vision service.
The World view uses the original room plan and fixed radio locations. It places
the registered LiDAR returns in east, north and up using the surveyed start,
including on reconnect with the robot powered down. A live zero at the marked
start aligns the current robot attitude to that room.

The floor beneath the initial optical center is zero. X points forward at zero,
Y left and Z up. The C3's front 8×8 ranges and BNO085 attitudes are paired on
the capture clock. At the mark, the spider turns and uses its fighting routine
to collect overlapping pitched views. It then chooses reachable viewpoints near
unknown or poorly surveyed floor, steers with measured turns and walks a finite
forward gait at a time. The planner routes around occupied cells using its nominal
14 cm footprint radius. It checks a fresh view for floor support across the
forward path and obstacles in the body envelope before each gait. A measured gap
between tall coplanar wall sections can provide a doorway boundary. Open-plan
spaces without a discernible boundary are one connected survey area. When the
assignment covers the whole connected space, `start REQUEST_ID --scope connected`
lets the explorer continue through observed traversable doorways. The initial
360° survey and subsequent pitched sweeps are part of both scopes.

After each forward gait the mapper registers new settled views against the
existing map using the IMU orientation and LiDAR planes in two independent
horizontal directions. It can turn for more overlapping views. An acknowledged
gait can travel a different distance on each cycle. Ranges gathered in transit
stay in the recording, and the native map receives the new views once their
position has been established. Pitched and turning scans at each viewpoint
carry an explicit in-place position prior. The IMU supplies relative heading.
These pose assumptions and the sparse sensor limit the accuracy of the map.

A completed survey requires several measured walking positions, distributed
panoramas, pitched returns around the room, and exhaustion of reachable
frontiers and viewpoint targets. A stall, lost localization, sensor outage,
unresolved boundary or exhausted motion/time budget leaves a partial map with
a reason. Unobserved surfaces remain unknown. The native spider world reader
and map stream show the accumulated 3D occupancy.

Each run keeps `raw.jsonl`, `zero.json`, `trajectory.json`, `status.json` and
`room.ply` under
`~/.local/share/biome-spider-vision/surveys/carpet-station/REQUEST_ID/`.
`replay FILE --output NEW_DIRECTORY` independently reconstructs the admitted
mobile views and their LiDAR positions from the recorded ranges and attitudes.
It also supports the earlier stationary recordings. `configure-world` selects
this world and saves the previous pointer. Reload the spider vision service
after changing worlds. `calibrate FILE...` fits the LiDAR/IMU mount from
several tilts and records source hashes and held-out error. `import-origin
RECORDING ZERO_JSON` publishes the specific recording identified by a witnessed
carpet zero.

### Navigate the saved space

From the same Mac launcher, `navigate REQUEST_ID --place carpet-mark` returns to
the carpet origin and original heading. Other named places come from the native
spider world's place list. `navigate REQUEST_ID --xy X Y` takes metres forward
and left in the carpet frame. Each trip uses the latest completed walking survey, falling back to a partial
survey with localized floor, or uses the source specified by `--survey SURVEY_ID`. A partial
survey can support destinations inside its observed traversable area.

A new trip opens the saved native range frames and takes a fresh 360° panorama.
It fits position and heading against independently observed surfaces. A matching
IMU epoch narrows the heading search. After a reboot, the search can recover a
unique pose from geometry alone. If the owner has returned the spider to the
original mark facing the original direction, `--from-mark` narrows the search
to that known starting pose. Ambiguous localization ends the trip before a
forward gait. The spider plans around obstacles, checks live floor support,
and registers its displacement against the saved map after each gait.

`status REQUEST_ID` reports the source survey, current phase, last verified
position and distance to the destination. An `arrived` result includes the
estimated arrival position and tolerance. `stop REQUEST_ID` also works on a
navigation trip. Trip observations and trajectory stay in the trip directory.
Replaying a trip uses the original survey revision to verify its initial pose
and subsequent positions.

## Shared metric rooms

Configure each participating LiDAR provider's `mapping.shared_space` with the same manifest path. The manifest identifies the physical survey and the native observation stores that contribute to that room. Each source records its robot ID, native world ID and database path. A source surveyed against a floor marker supplies its `surveyed_start` binding and the `source_survey_revision` recorded in its native zero links. A gimbal source with ENU surveyed starts uses `registration: "gimbal_surveyed_start_enu"`. Enrollment preserves the source's own origin and existing archives.

Both providers serve the same ENU room ID, pinned revision, aggregate obstacle probabilities and surface coordinates through `robot.world.read`. Each room voxel occurs once. Per-submap point indices record which robots observed it. Qualified placements come from survey evidence or a validated geometric registration with a grounded reference. Unplaced captures remain available through `robot.map.obstacles` using their source world ID, submap ID and native revision. The current robot's localization and scan controls retain their robot identity.

The metadata index beside the manifest records source revisions and survey versions. It caches one shared, rebuildable room product. Both readers can access either source through its SQLite archive while that robot is offline. Historical map revisions retain their original paths and frames.

## Shared metric rooms

Both robot-vision providers can read the same room through `robot.world.read`.
A small SQLite index beside the room manifest pins each room revision to the
source database revisions and alignment evidence that produced it. Range frames
and original per-robot maps stay in their source databases. The room combines
registered measurements in common metres. The Local view preserves each scan,
including scans whose placement is still unknown. A historical local read uses
the owner's `robot_id`, source `world_id`, `map_id` and original revision.

Run `configure_shared_space.py` from the robot-vision installation to preview
membership. For the commissioned bedroom and its two enrolled providers use

```sh
python configure_shared_space.py \
  --state ~/.local/share/biome-robot-vision --state ~/.local/share/biome-spider-vision \
  --survey ~/.local/share/biome-robot-vision/survey-world.json \
  --source-survey-revision spider carpet-station-v1 \
  --manifest ~/.local/share/biomerte-worlds/8f2a45a8-2761-4980-a1f8-d5492537f929/shared-room.json
```

Apply the same command with `--apply` while the two native vision services
are stopped, then start them. Repeating enrollment preserves recorded geometry
and existing ownership. Each survey keeps its own manifest.

For an unsurveyed room, pass `--space-id ROOM_ID --local-reference OWNER
SOURCE_WORLD MAP_ID SOURCE_REVISION` in place of the survey options and choose
a manifest for that room. The selected archived scan must contain measured
geometry. Its local forward/left/up axes define the new room origin. Other
submaps appear in the room once geometric registration qualifies their pose.
