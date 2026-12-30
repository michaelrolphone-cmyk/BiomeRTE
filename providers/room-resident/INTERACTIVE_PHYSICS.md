# Interactive material fidelity tier (M2 retained state)
 
Owner explicitly selected approximate interactive simulation. Default interactive
policy: 120 mm garment chart target, 35 mm skin contact proxy, three bounded
position-based projection sweeps. Full/capture policy and the existing exact
variational material solver remain distinct. Construction/cut/seam paths and
explicit full requests retain the existing exact solver. No native model or
Android dependency changes. This is a dissipative coarse local-rest
approximation, not the authored nonlinear work law. Receipts mark
`quality=interactive-position`, `fullWorkChecked=false`, with actual
geometric endpoint evidence and kinetic projection measurements.
 
Private persisted wardrobe checkpoint SHA256 18c2a4074269117962167237ae9c8eaf01ff33fdeeed84da7100b77494b56f48
(88,873,445 bytes), exact recorded skin topology 189,988 faces. This persisted
marker was not assumed to match current owner epoch. No private geometry is
included. Top 7,920 -> 908, bottom 33,024 -> 2,384 physical triangles, independent
dense visual reconstruction retains 40,944 triangles. Skin proxy 3,328 faces.
Transition visual position error <= 5.77e-14 m, original mass error <= 4.43e-15 kg,
impulse error <= 6.47e-16 Ns. The old strict roundoff rejected this sub-picometre
bottom transition; explicit interactive scale-aware precision accepts it.
 
The unchecked nonlinear coarse solver ran quickly but was unstable, reaching
2.37e14 J and 12 cm body penetration; it is NOT the delivered solution.
Bounded position projection with coarse local rest and kinetic dissipation,
actual contact and static endpoint tests:
 
- `interactive-physics-actual-accepted-floor-1798591040513`: 16/16 actual
  1/45 s intervals, dense reconstruction included. Warm median 251.3 ms,
  mean 305.85 ms (3.27 accepted intervals/s), 0.70 mm peak endpoint penetration,
  retained kinetic energy 0.00346 -> 0.000447 J; one contention outlier 1.12 s.
- `interactive-physics-actual-moving-qualification-1798591464458`: isolated
  +40 mm motion of actual saved skin over eight intervals, 8/8 accepted,
  warm median267.1 ms/mean342.6 ms (2.92/s), 0.700 mm peak endpoint.
- `interactive-physics-actual-quilt-floor-1798591167561`: actual folded quilt
  sequence177357 and authored furniture; 18/18 intervals, warm median passive
  13.77 ms, moving9.31 ms, isolated real grip9.50 ms; peak endpoint8.86 mm.
 
These are actual material intervals and reconstruction, not owner end-to-end
frame or database custody rates. Body rig loading, accepted renderer publication,
durable full checkpoint serialization/transport and live native task motion
remain to be measured after scoped activation. Full-resolution capture still
must earn its own exact acceptance; no image quality claim from this approximate
tier. Existing exact wardrobe and room checkpoint formats retain compatibility,
with optional exact binary64 interactive rest reference when active.
 
23 relevant JS tests and policy2/2 passed, broader Python fabric13/14 with
existing mixed fixture asset-route mismatch; canonical-only adaptive fixture
expects an export absent from the actual live baseline. No live release or
resource interruption performed by this work.
