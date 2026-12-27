# Paired lower material construction: isolated nondeployable prototype

This local detached source is an experimental record, not a release. Do not
install it. The verified gold base is 4c13831a0839b94d13dfef5bf59a792963f83082;
the independent live skirt ring/contact correction remains side 02bad6a8.
Current proposed paired runtime is not selected in canonical garments.js.

## Measured root causes and useful results

* Original authored Short reference: 335 proper physical-shell and 234
  proper dense self-crossing pairs, including 237 shell leg/fold and 74
  dense left/right branch crossings. Thus a reference-world normal is
  not a reliable unilateral contact side for this visual asset.
* Full actual winding audit identified seven raster-derived edge normals
  pointing into the body and two open/seam locations with both sides
  outside. Explicit winding-based finite disputed-side verification
  cleared nine false initial constraints without deleting any body skin.
* Exact dense material attachment geometry corrected hem mean reference
  proxy gaps 2.41/2.48 mm to 10.6/11.3 nm. Independently qualified and pushed
  cb109348; native actual one-factor/multiple RHS and KKT source e34ffc1d.
* Actual folded geometry is a separate 420-vertex, 672-triangle, five-row
  ring per leg. Authored folded material is predominantly inside its
  parent sheet (46/78 and 43/78 sampled inward, mean -2.58/-2.68 mm).
  It is not proven bonded throughout and has not been collapsed into a
  laminate. True closest open parent boundary has 84 vertices, mean
  distance 2.97–3.00 mm; unrelated opening >181 mm away.
* Reconstructing actual fold ring and true open seam, preserving all
  five cross-sectional rows, reduced proper shell self pairs 264→62
  and leg/fold pairs 215→12 at body-clear initial geometry; dense proper
  self pairs 201→158. Actual seam endpoint neighborhoods reduce redundant
  nominal rows 945→118 without changing proper crossing count.
* Consistent shared material frame and source-column mapping: direct
  assembled dense main charts have zero cross-leg proper intersections
  and 27 within-panel, with zero opposite-limb envelope conflicts.
  Physical leg/fold proper crossings zero. The original source dense
  detail transfer instead produced 294 rendered cross-leg and 665 total
  proper pairs, raw body 138 and signed inside 25.
* Rebinding the visible material detail against the actual assembled
  geometry preserved source triangles and reduced rendered cross-leg
  294→0, total dense 665→118, raw body 138→28 and signed inside 25→12.
  Coarse physical shell remains 92 proper self pairs (39 cross-leg).
  The rebind is a geometry proof only; attachment sample migration,
  adaptive physical remeshing, motion/friction and work acceptance remain.

## Why not deployed

The prototype does not have a fully feasible physical starting geometry.
Hard-contact retries are resolving conflicting source faces, not merely
slow numerical factorization. Static self reference-side constraints
became infeasible because the reference itself crosses. A rank-revealing
dual Newton experiment was rejected and removed; original exact native
multi-RHS/Schur fallback remains on gold. No arbitrary clearance tolerance,
hidden triangle culling, body anchor, or source-name exclusion accepted.

Next implementation: build physically consistent sewn chart initial
embedding with adaptive shell refinement at branch/curvature/true seam,
remap all material attachments and dense render samples to this assembled
chart (rest lengths remain intrinsic), independently validate exact body
and proper self geometry, then add complete contact/friction/work and
actual drag/settling/pose/ray parity, and measure full browser end-to-end
performance. Do not deploy an incomplete candidate or claim calibrated
through-thickness compression.

Isolated fixture launcher /tmp/room-native-fixture-run.sh, neutral actual
enrolled rig only. Last audits /tmp/paired-direct-embedding.out and
/tmp/paired-assembled-rebind.out. No live resident, style, media, Android,
or provider mutation was made.
