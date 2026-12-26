# Native passive hand tactile evidence

`measureTactile(sim, joints=sim.joints, modelParent=sim.root.parent)` in `web/body_tactile.js` reads the solved enrolled cast after restoration of its actual actor transform. Invoke after the native pose/deformation step; it must not be called while the kit is using its identity physics frame.

The existing contact15 solver supplies the actual labelled palm/finger/thumb probes and native sphere radii. Every probe measures the nearest triangle of the currently deformed body, outfit, hair or other rendered cast geometry. Triangle vertices follow the real skinning/morphs or solved free garment/hair buffer in room metres. A cached per-instance bounding hierarchy is refitted to current vertices, never to rigid rest geometry. The source hand's own continuous skin is excluded; the other hand and adjacent arm remain measurable, with anatomical adjacency marked. The normal follows the actual triangle winding; the signed normal-side value alone does not prove inside/outside of an open mesh.

The output contains receiver mesh/part/triangle and exact nearest-point XYZ, wound normal, native probe centre/radius and signed clearance, per-hand palm and finger-region summaries and a full overlap list. A negative clearance indicates the native spherical proxy intersects the nearest surface; it does **not** establish nonpenetrating contact, pressure, force, friction, pain, a successful goal or direct skin contact through clothing. For nonuniform scale the native sphere radius range yields `uncertain-overlap` where appropriate. Clear and unavailable are distinguished. Own-hand interdigit pressure, body-wide receptors and room-object forces remain outside this module.

## Qualification

```
PORTRAIT_PACK=/path/to/enrolled/portrait.gz node --test tests/body-tactile.test.mjs
```

The real-rig test uses a clothed neutral cast and the existing native arm goal/grip pipeline, not relocated probes or overwritten joints. It checks actual face and rear garment overlap, a physically missed far goal, and release. It runs in isolation; no operational resident action or cloud service. The synthetic triangle test checks distance/normal, dynamic triangle movement, nonuniform-scale uncertainty and unavailable.
