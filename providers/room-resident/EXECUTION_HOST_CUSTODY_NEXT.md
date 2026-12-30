# Exact current wardrobe custody: source-only next unit

This builds on host-compatible side1969ae7b and reported local restore +
host-local physical advancement (initial replica only). It does not enable
hosted mode on production and is not another solver.

Implemented:
- execution_custody.export_current copies exact accepted marker, original
  compressed/native BRP1 or BRD1 patch, original anchor and one exact binary
  base where present. Rejects a marker not belonging to accepted body clock
  and physical epoch; no new sampled geometry.
- adopt_current reuses existing validated wardrobe_checkpoint preparation
  and store transaction, including existing binary spool, anchor signature,
  exact digest, fit, joint pose and material identity checks. A wrong packet
  rolls back active marker/frame and does not remove unrelated source pins.
  Full base is restored as an immutable verified dependency, never as another
  delta or decoded approximation.
- Existing Room.complete now retains the exact current custody package in
  periodic snapshot; Room.load imports that package before native renderer
  restore. Existing old private retained fixture remains explicitly marked.
- Real codec neutral test exercises BRP1 full -> BRD1 delta in independent
  SQLite stores and proves identical original payloads, marker, base,
  source pin retention and rejection of corrupt/stale packets. No enrolled
  replay, live startup or paid workload performed. This is not throughput
  qualification: snapshot currently includes the full physical payload and
  redundant compact package; next integration should use a reference-backed
  physical snapshot with exact dependency materialization, so the same
  immutable bytes need not be transported twice.

Why not enable existing Service yet:
1. Current actual mixed server routes many independent owner/renderer writes,
   and Resident.clock still unconditionally calls World.tick. The previous
   canonical Service startup never installed a World.begin delegation hook.
   A single physical authority must be enforced at World entry points
   including brain/Nova and explicit owner moves, garment fit/style,
   fabric/supply, pause, comfort reflex and physical tick. Use existing
   sensenova_manual.is_room_action native classification (PHONE, text,
   photo/video, media status and cognition stay on Mac); don't duplicate
   the existing host command journal. Pause must maintain Mac Android control
   and scheduler semantics independently of remote body command; World.pause
   currently calls tick and clears real phone/fit state. Cannot use wholesale
   old server or a global pause/lock.
2. Host snapshots currently include w.s activity and native action ID but
   Service.project PHYSICAL omits activity and _wardrobeCheckpoint. Pending
   Mac operation uses a separate command ID from native host action ID.
   Add exact projection/alias contract before calling adopt_current on Mac;
   no local tick/finish of projected remote body, reconcile only actual
   durable outcome. Correct native material receipt source must carry
   accepted clock/epoch and matching activity physicalFrame, never translate
   or invent these. Persist state + marker adoption atomically. Initial
   production migration must be fenced by a real full renderer export
   barrier and exact wardrobe package; physical_seed and archive-only
   retained_fixture_seed are not production seed paths.
3. Capture source archive: preserve source ID and original compressed source
   digest/bytes, ref tuple, exact anchor/patch/base and camera bases,
   capturedAt, quilt/shop/physical epoch. Existing save_retained binds only
   the current exact marker or a prior reservation. A later coordinator
   cannot blindly call it after clock/marker advances. Transfer source
   custody over existing epoch-bound channel with an accepted-boundary
   attestation and source pin BEFORE exposing owner/eye pixels that reference
   it. Preserve viewer delivery/source pins and pending shutter IDs until ACK.
   Use capture_refinement.read_snapshot/_validate/read_interactive_source
   and the existing immutable content-addressed storage; never assign new
   source ID or copy private user conversation/device state. To avoid
   copying archives per step, use per-source reserved immutable dependency
   pin and on-demand retrieval, then source acknowledgement. A displayed
   source must remain readable after host loss, or be honestly unavailable;
   no current-state substitution. Do not invent aged-out historical rows.
4. Existing ViewGateway.forward only accepts old stream/control envelopes.
   Current signed site uses direct owner Android stream/snapshot, camera
   wait+exactPose/frameEnvelope, captureAck/capturePending and exact source
   shutter requests. Integrate actual camera-only owner route through epoch
   gateway without forwarding Android/owner credentials. Implement source
   delivery pin/ACK before frame forward; current host render route does
   not publish current independent owner/eye retained-source metadata on
   that transport. Preserve old current Mac owner Android route.
5. Existing host initial checkpoint cadence 5 seconds after pack, director
   polls .5s. Test future advanced authority snapshot, not merely host
   clock: clock>origin, matching source/rig/epoch, physical.identity.clock
   and exact wardrobeCustody.marker.frameClock same accepted clock. Drain
   then second-host rehydrate exact accepted source with checked source
   archive. No new run without root approval. Remote graphics/current CUDA
   catalog not qualified; current RTX lease lacks required graphics/sandbox.

Exact mixed side: 6866405b38e46ab7fadde5fbbb09caebe17c3d43; canonical runtime deliberately unchanged.
