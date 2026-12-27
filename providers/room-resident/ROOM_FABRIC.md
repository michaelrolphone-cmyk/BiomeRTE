# Room quilt material and contact

The quilt has one free 17 × 19 grid in room metres. Its 576 triangles use the shared textile shell, including the authored rest metric and signed fold angles. The original stripes, piping and fringe follow the solved triangles. The grid has no bed or body anchors. The workroom and quilt pass their surfaces, seams and grips through the same integration transaction. The posed wardrobe supplies its deformed triangles for relative contact. Recorded rigs that supply only garment particles retain a sampled upper surface for contact.

The source renderer owns the solve. Replay and targeting retain the original millimetre grids. New receipts also carry both exact position samples, the accepted substep, adaptive refinement state and per-triangle material history. The previous sample can be only 1/5760 s old, so reconstructing velocity from the millimetre grids would introduce substantial errors. The server validates the binary checkpoint against both grids before persistence. Older saves lack material history and start with the original 1/45 s interval. The first load of such a grid can require support reconciliation. The solver distributes corrections across the shell, preserves incoming velocity and reports the maximum displacement and energy change separately from dynamic work.

The bed proxies distinguish the deck, headboard and feet. Swept capsules along the rounded mattress and deck edges catch contacts inside triangles. The rigid cushion undersides allow approximate compression where they meet the mattress. The actual cushion compression curves and quilt material response are unmeasured.

The resident can pinch a point `[u,v]` on the material, move the held point to a room-space `[x,y,z]`, or release it. The existing `move_object` route carries the quilt by a material point. The enrolled rig measures contact at opposed finger pads. Their closure and material friction limit traction. A lost grip or rejected solve cannot confirm a successful pull. The physical effects of misses and unreachable requests are distinguished from successful grabs in the native action receipt. No “make bed” or “cover body” script is involved. The manual SenseNova protocol offers measured landmarks plus a registered continuous material view or horizontal and vertical room projections for target selection. An action’s end time is not proof it succeeded.

Owner Fabric Grab uses the same pointer controls as clothing. The source ray-picks the actual visible quilt mesh, maps the hit triangle back to its material coordinates, and applies a second temporary point constraint while the pointer is held. Releasing clears only the owner constraint, so the quilt settles naturally and the resident retains any independent hand grip. Streamed owner adjustments persist the measured shape and final settled result; temporary local preview follows the existing clothing preview semantics.

## Reproduce in an isolated checkout

- `PYTHONPATH=.:tests python3 -m unittest test_room_fabric test_room_fabric_feedback test_unified_quilt`
- `node --test tests/unified-quilt.test.mjs`
- `node --test tests/room-fabric.test.mjs`
- With the project's enrolled rig pointed to by `PORTRAIT_PACK`, use `PYTHONPATH=. python3 tests/qualify_room_fabric.py` and `PYTHONPATH=. python3 tests/qualify_room_fabric_drape.py`. These use temporary native Worlds, not an operational resident. One exercises manual commands while the reasoning brain stays paused; the other isolates cloth landing on her actual clothes and body.
- `python3 tests/qualify_room_fabric_raster.py` renders the original mesh in a temporary local-only headless WebGL session and compares rest, lift and release pixels. `CHROME` can select the local executable.

See [Fabric and sewing](TEXTILES.md) for new material, tool, fitting and qualification details.
