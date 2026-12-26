# Room quilt material and contact

The quilt has one free 17 × 19 material surface in room metres. Its head/foot and side trim, striped panels and fringe remain the authored render geometry. Each render vertex follows its cell and local surface frame. Stretch, shear, bend, gravity, friction, self-contact and swept body/bed contacts change its shape; the solver also tests registered furniture and props against bounds of their authored components, so the space between table and chair legs remains open. Broad-phase tests eliminate unrelated objects. No vertices are attached to the bed or avatar. The support from the enrolled avatar also samples her **currently visible, deformed garment particles**, not an outfit name or a pose label. Like other real-time cloth solvers this is an approximation, not a finite-element textile model.

The Room’s source renderer owns the solve. Viewers and replayed photo/video captures consume the recorded geometry. The source’s receipts carry both positions and the previous integration positions, quantized to a millimetre. The server saves the result with the room state; reopening the viewer is not a bed reset. Before the very first feedback the native planner can target the shared **authored** rest pattern, but it cannot report a physical result from this pattern.

The resident can pinch a point `[u,v]` on the material, move the held point to a room-space `[x,y,z]`, or release it. The existing `move_object` route carries the quilt by a material point. The hand and material must actually meet: on the enrolled rig this is measured from opposed finger pads. The physical effects of misses and unreachable requests are distinguished from successful grabs in the native action receipt. No “make bed” or “cover body” script is involved. The manual SenseNova protocol offers measured landmarks plus a registered continuous material view or horizontal and vertical room projections for target selection. An action’s end time is not proof it succeeded.

Owner Fabric Grab uses the same pointer controls as clothing. The source ray-picks the actual visible quilt mesh, maps the hit triangle back to its material coordinates, and applies a second temporary point constraint while the pointer is held. Releasing clears only the owner constraint, so the quilt settles naturally and the resident retains any independent hand grip. Streamed owner adjustments persist the measured shape and final settled result; temporary local preview follows the existing clothing preview semantics.

## Reproduce in an isolated checkout

- `python3 -m unittest discover -s tests -p test_room_fabric.py`
- `node --test tests/room-fabric.test.mjs`
- With the project's enrolled rig pointed to by `PORTRAIT_PACK`, use `PYTHONPATH=. python3 tests/qualify_room_fabric.py` and `PYTHONPATH=. python3 tests/qualify_room_fabric_drape.py`. These use temporary native Worlds, not an operational resident. One exercises manual commands while the reasoning brain stays paused; the other isolates cloth landing on her actual clothes and body.
- `python3 tests/qualify_room_fabric_raster.py` renders the original mesh in a temporary local-only headless WebGL session and compares rest, lift and release pixels. `CHROME` can select the local executable.

See [Fabric and sewing](TEXTILES.md) for new material, tool, fitting and qualification details.
