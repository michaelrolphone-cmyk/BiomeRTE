# Fabric and sewing in The Room

## Using the workshop

In an enrolled Room, open Wardrobe → Fabric & sewing supplies. Choose **Complete worktable**, select a material, dimensions, colour and pattern, then choose **Supply items**. Existing saves start with no extra furniture. Supply the complete table once and add individual pieces or tools as needed. A new table uses the same initial location. The **Sheet over mattress** option uses the mattress's current transform. It leaves the existing quilt in place.

The **Inspect** menu lists every panel, tool and join by ID. Details include measured mass, topology, parent, stretch, contacts, article membership, holding hands, seam extension, available thread and tape readings. Owner **Fabric Grab** ray-picks the nearest visible mesh. Its temporary drag ends on release. A resident grip is independent. The owner can adjust width, length, depth, overall scale and attachment on the selected piece.

The resident can select two material points on a sheet with different hands. A subsequent command must identify the hand when the same panel has two grips. Tools require one hand. Failure to reach an item, lost contact, missing thread or a stroke away from fabric can leave the requested result unachieved.

| Native action | Inputs and physical result |
| --- | --- |
| `take_textile` | Select an ID and hand. For cloth, choose an original material coordinate in metres. A grip requires opposed solved pads near that point. |
| `move_textile` | Target hand XYZ in room metres and optional yaw in radians. The tool rotates with the measured pad axis. A slipping grip can be lost. |
| `release_textile` | Fingers open. Gravity and remaining grips or joins continue acting. |
| `operate_tool` | Request 0–1 closure. Measured pad spacing drives actual travel. Check the resulting events, including misses. |
| `wear_textile` | Bring a held point near a selected joint to fit the article. Other vertices remain dynamic. Permanent joins determine which pieces share a wardrobe entry. |
| `remove_textile` | Clear the fitting while holding the piece. Seams and inventory identity survive. |

These are native action arguments. There is no production garment recipe. Reference images can be examined through existing vision facilities. A motion label and selected measured operations can train the existing native motion learner. The model supplies movement estimates. A subsequent physical attempt must still establish its own grip and effects.

## Physical state and ownership

- `textiles.py` issues supply IDs and epochs, resolves commands, exposes measured state, and validates renderer packets before updating the World. The renderer reports the current action ID, epoch, room revision and increasing step. SQLite checkpoints and capture frames preserve the mesh, previous integration positions, grips, seam references and tool state. Owner supply and fitting changes invalidate older renderer packets.
- `web/textile_mesh.js` stores reference coordinates in metres, triangle connectivity, current and previous positions, and persistent ancestry. The cutting plane intersects deformed faces over a finite interval. Interpolated UV and both position fields preserve material location and local velocity. Split vertex fans open the slit. The largest connected component retains its ID. Disconnected children acquire new IDs. Per-root reference area and mass are checked before accepting a save.
- `web/textile_physics.js` uses the Room's 45 Hz integration step, swept collisions and six constraint passes. UV directions weight stretch and shear. Opposite vertices constrain bending. Reference triangle mass weights contact, joins and pinches. Vertex-to-face tests cover layers and nonadjacent folds. The native body, garment envelope, quilt surface and registered room components provide support. Existing [quilt](ROOM_FABRIC.md) and wardrobe solvers retain their own topology and fitting logic.
- `web/textile_shop.js` tests finite blade travel during closure. A needle stroke samples physically adjacent layers, consumes thread and creates material-space links. A clip makes reversible temporary links. A seam ripper removes a nearby stitch. The machine advances its phase with handle pressure and feeds contacting material after a threaded penetration. A spool transfers thread to a nearby needle or machine. Tape reports distance between two contact locations.
- `web/textile_view.js` owns the authoritative workshop in the source scene. The independent observer receives its current snapshot with the body pose. Captures carry workshop topology changes through `web/film.js` and `cycles_scene.py`. Geometry replacement is scoped to workshop objects.
- `web/body_tactile.js` tests native hand probes against actual visible triangles. `articulation.py` and `native_motion_learning.py` expose measured textile feedback alongside body evidence. `fabric_grounding.py` supplies the material footprint, vertex landmarks and continuous world projections for SenseNova. The physical effect receipt is independent of command admission.

### Materials

Owner POST requests to `/api/textiles` accept `kind` of `kit`, `panel`, `bedding`, `roll`, an individual tool name or `fit`. Panel dimensions and optional individual supply centres use metres. `quantity` is an integer. The seven named response sets are modelling estimates. For a custom material supply a name, colour, pattern and all nine numeric properties. For example,

```json
{
  "kind": "panel", "material": "cotton twill", "color": "#3b6974",
  "pattern": "check", "width": 0.42, "length": 0.32, "quantity": 2,
  "properties": {
    "density": 0.24, "thickness": 0.00065, "warp": 0.93, "weft": 0.83,
    "shear": 0.52, "bend": 0.08, "friction": 0.52, "damping": 0.035,
    "roughness": 0.8
  }
}
```

Density is kg/m². Thickness is in metres. Other coefficients are dimensionless solver or surface responses from 0 to 1. Width and length fitting change constraint rest dimensions, while depth scales the local fitting offset. Neither changes reference mass.

## Qualification

Run from `providers/room-resident` with project dependencies installed. The native checks use a temporary database, a local enrolled `PORTRAIT_PACK` and isolated manual commands. They do not run the resident planner or alter her live memories.

```sh
export PYTHONPATH=.:tests
node --test tests/textiles.test.mjs tests/room-fabric.test.mjs tests/body-tactile*.test.mjs tests/closet*.test.mjs tests/observer*.test.mjs
python3 -m unittest test_textiles
node benchmarks/textiles.mjs
python3 tests/qualify_textile_view.py
python3 tests/qualify_textiles_native.py
python3 tests/qualify_textiles_native.py --fabricate
python3 tests/qualify_textiles_native.py --learn
```

Set `CHROME` and `BLENDER` if needed. The viewer check uses the live bedroom WebGL code in a local Chromium fixture. It reads pixels, cuts and separates material, then compares two 320 × 240 frames. CPU Cycles renders the isolated workshop geometry for both frames. Use `--web-only` to run only the WebGL part. The enrolled test prints elapsed time for pose, collider generation, solving and scene synchronization. These measurements exclude drawing, transport, tactile queries and model inference.

## Limits and further qualification

The constraints approximate cloth. Material presets need physical calibration. Fast sliding, thin folds, near-coincident cuts and deep stacks need further stress testing. Body barriers use capsules and sampled clothing. Contact probes measure geometric overlap. They cannot measure force. Tool motion approximates yaw and closure, with simplified gravity and support. The machine models phase, thread consumption and feed without full lockstitch, tensioner or bobbin mechanics. The tape measures straight-line distance. Patterns are procedural. Large sheets and accumulated scraps increase both contact work and checkpoint size.

Constructed pieces stay in a separate physical collection alongside the original outfits. Fitting currently provides one optional local attachment per piece. Existing authored Silk outfits and the original quilt cannot be cut directly. The qualification fixtures test physical operations and model fitting independently of autonomous design. A finished outfit designed, sewn, fitted and worn independently by the resident remains unverified.

## Measured results on December 26, 2026

The isolated M2 run used the enrolled rig at `9ff7330d966b5e41d19e7549a82c26185e064401`. All 19 selected JavaScript tests and nine textile Python tests passed. The selected JavaScript suites cover textiles, closet looks, closet rail and tactile probing. No production service or paid GPU was needed.

The fixture supplied two 75 × 145 mm panels. The articulated right hand picked up a needle, placed a stitch through both layers, released it, picked up the scissors and made a partial cut. SQLite reload recovered two panels with 48 triangles and one join. The negative control closed the scissors away from cloth with no cutting effect. Separate topology tests split fully disconnected pieces, preserved both grips through a split and checked repeated curved cuts and material balance. Three-layer tests checked thread exhaustion and depth ordering.

The enrolled tactile measurements included needle and join overlap. The first attempt yielded 17 samples and missed the learner's onset coverage. Sampling the onset twice yielded 18 verified samples and 17 consecutive pairs spanning phase 0.06 to 1.00. The temporary World trained and reloaded version 1 of the labelled direct-control and body-pose models. This tests data acquisition, fitting and persistence on one stroke. Independent reproduction on unseen materials remains to be tested.

| M2 scope | Median | 95th percentile |
| --- | ---: | ---: |
| 63 vertices and supplied worktable, 220 fixed steps | 0.306 ms | 1.184 ms |
| Two free pieces, 97 vertices total, 220 fixed steps | 0.475 ms | 0.986 ms |
| Enrolled textile update, 205 samples | 1.760 ms | 4.840 ms |
| Solver portion of enrolled update | 1.274 ms | 4.194 ms |
| Room and garment collision shape preparation | 0.301 ms | 0.878 ms |
| Mesh synchronization | 0.105 ms | 0.283 ms |

A single split took 2.262 ms. The enrolled fixture advanced 72 ms of simulated time per update with a median of three fixed steps. Constraint and contact solving dominated the measured cost. The source shares the current solved pose and uses conservative capsule and garment bounds to skip distant contacts. Earlier measurements used different stances, sample counts and host loads. These figures cannot establish end-to-end frame rate or a controlled speedup.

Chromium WebGL 2 changed 6,123 pixels in the fixture on both Linux and the M2. Blender 4.3.2 CPU Cycles rendered distinct frames on Linux with the workshop object count changing from 134 to 135. The wider Python selection on Linux ran 118 tests with 105 passes, nine skips, three failures and one error. The same four cases were present before the textile changes. They concern two practice-world expectations, peer video and a SenseNova object destination. A separate silent-encoder fallback test also failed in this Chromium environment and reproduced on its unmodified parent `498bf4d`.
