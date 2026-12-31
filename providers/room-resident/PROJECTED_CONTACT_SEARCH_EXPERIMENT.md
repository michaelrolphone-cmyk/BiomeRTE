# Dormant projected-contact line-search experiment

This is a source-only portable CPU experiment. It is disabled unless
`TEXTILE_NATIVE_PROJECTED_SEARCH=1`; ordinary production solver configuration does not enable it.
It does not modify damping, material equations, contact depth, friction,
constitutive history, strict positive-work rejection, or endpoint clearance.

On a strict native trial that remains positive after ordinary spatial
retry, rewind the exact same accepted leaf checkpoint and backtrack the
material descent quotient (0.4 nominal, multiplied by 0.5, 0.25, ...).
Recompute **all** material, attachment, self and external contact
projections for each trial. Compare actual signed physical work gain.
Retain an improved trial only when it passes the unchanged strict local
work law, and leave final independent clearance/physical state checks to
the existing caller. Stop searching on worsened/nonfinite gain or
improvement at the existing energy-relative roundoff scale. Never blend
a penetrating old geometry into an accepted contact solution. On
exhaustion, use unchanged rewind and temporal subdivision. No partial
time advance is invented.

## Evidence

- Live retained wardrobe checkpoint 753ab41f: initial top energy
  0.23033145 J, kinetic 0.00020486 J. In a first short normalized leaf,
  12 sweeps gave +0.00044794 J unexplained gain and 24 sweeps gave
  +0.00195849 J; temporal subdivision reduced the measured gain.
  Later 24→48 sweeps produced +0.01093→+0.02623 J. These trace
  values are not a claim that a particular contact phase is exclusively
  responsible. The material's internal Armijo objective is evaluated
  *before* full contact projections, so it does not enforce this actual
  final physical work balance.
- Portable actual native outer reference: unchanged positions, previous
  positions, constitutive history and energy; force delta 1.39e-17 N.
  Existing rail reference reports 21 strict-zero-unresolved intervals.
  Existing native receipt/skin subtree test plus projected-search
  selection (success, worsening, and roundoff stagnation) passed.
- In the neutral sewn static rail control, 12 accepted exact clearance
  intervals followed by a rejected clearance endpoint in both arms.
  A controlled impact case rejected both arms at its first clearance
  endpoint with exact rollback. Those physical controls did not enter
  the new projected-search recovery branch; therefore they establish
  unchanged normal/rejected behavior only, not its convergence benefit.
- Latest actual enrolled wardrobe request was not available as a frozen
  native packet. An isolated attempt to restore the exact durable
  checkpoint refused a visible-rig identity mismatch (20 actual vs 39
  expected posed meshes), so no claim of matched enrolled calibration
  is made. The capture worker's actual static refinement did not reach
  dynamic integration. No production activation, no new rental, no
  performance or convergence claim.

A real current enrolled accepted/rejected sequence including
phase-resolved work, clearance and elapsed wall time is required before
enabling the experiment. A faster valid shorter horizon requires
regenerating body/skin/handle endpoints at that horizon; the current
whole-interval commit protocol cannot credit an accepted prefix alone.
