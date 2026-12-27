# Textile material data and calibration

[Wang et al.](https://jamesobrien.com/papers/Wang-DDE-2011-08/index.html) motivate measuring anisotropic stretch and bending at several amplitudes. The published endpoints available for this fit constrain a much smaller response model. The two wool-blend coupons have published low-load measurements. Their loading fits reproduce the table inputs, but they fail the unloading check. The original seven workshop presets, the wardrobe reference and the quilt reference remain provisional. They retain the previous areal masses and thicknesses where available. The construction name never selects a constitutive equation.

## Material interface

An owner supply through `POST /api/textiles` can name a preset or carry a complete definition. The example below uses assumed coefficients. A construction family can have any name.

```json
{
  "kind": "panel", "material": "sample 12", "color": "#436979",
  "width": 0.2, "length": 0.3,
  "properties": {
    "density": 0.22, "thickness": 0.0007, "roughness": 0.67,
    "construction": {
      "family": "interlock", "structure": "two needle beds",
      "threadsPerMetre": [1150, 900], "diameterM": [0.0003, 0.0002],
      "linearDensityTex": [18, 21], "yarnModulusPa": [800000000, 700000000],
      "fibres": {"linen": 0.6, "cotton": 0.4}, "twistPerMetre": [600, 500],
      "crimp": [0.1, 0.07], "packing": 0.7, "porosity": 0.4,
      "surfaceRoughnessM": 0.000008, "repeat": [[1, 0], [0, 1]]
    },
    "response": {
      "membrane": [[300, 30, -6], [30, 250, 4], [-6, 4, 14]],
      "bending": [[0.000004, 0.0000004, 0], [0.0000004, 0.000002, 0], [0, 0, 0.0000009]],
      "hardening": [1500, 840, 65], "compression": [0.42, 0.32, 1],
      "viscosity": 0.007, "drag": 1.8, "relaxationTime": 0.25,
      "relaxationFraction": 0.18, "staticFriction": 0.62, "kineticFriction": 0.5
    },
    "provenance": {"default": "assumed"}
  }
}
```

- `density` is areal mass in kg/m² and `thickness` is the full thickness in m. `roughness` is a dimensionless rendering input. Surface height variation in m is separate. Neither controls friction.
- Construction pairs use material u, v order, normally warp and weft or the selected knit axes. Use either `radiusM` or `diameterM`. Yarn count is tex (g/km). Crimp is excess yarn length divided by projected length. Fibre names may be a list when fractions are unknown. A fraction map must sum to one. Packing and porosity describe the yarn and fabric respectively. The repeat grid gives binary surface detail. Knit motifs are schematic.
- The symmetric membrane and bending matrices use the component order u, v, shear and u, v, twist respectively. Membrane resultants are N/m. Bending rigidities are N m. Strains are axial extension ratios minus one and the dot product of the two deformed basis vectors. The shear term agrees with engineering shear at small angles. The elastic energy per reference area is `eᵀ C e / 2 + Σ hᵢ eᵢ⁴ / 4`. The three `hardening` coefficients have units of N/m.
- In compression the two axial diagonals are multiplied by the corresponding ratios. The shear ratio must be one. The compressed matrix must remain positive definite with all couplings intact. Any tensile diagonal restored from that state adds nonnegative energy. Both matrices must be symmetric. Normalized determinants at or below 1e-12 are rejected to avoid a nearly singular fit.
- `viscosity` multiplies stiffness and strain rate, in seconds. `drag` is a free velocity decay rate in s⁻¹. The relaxing branch holds a fraction of elastic response and approaches current strain over `relaxationTime` seconds. This gives a history-dependent loop. It does not capture all rate-independent yarn friction. Static and kinetic friction coefficients are dimensionless.
- Provenance can add lists of `measured`, `inferred` and `assumed` fields to `default`. A custom measured claim needs both `source` and `uncertainty`. Owner reports remain labelled.
- Legacy materials retain their original saved fields. The runtime resolves missing matrices in memory. The approximation scales the reference matrix by diagonal congruence using old warp, weft and shear ratios. The same direction ratios scale hardening and the old bend ratio scales the bending matrix. A floor of 0.0001 preserves positive definiteness. Unknown legacy names use the provisional cotton profile, with the original mass, surface and thickness. Matching the previous 45 Hz attenuation gives `drag = −45 log(1−damping)`, with residual velocity bounded below by 1e−12 for this conversion. These proxies cannot identify physical moduli from old solver settings.

For a kit, machine or needle, `threadAxialN` specifies thread axial rigidity EA in N and `threadStrengthN` the breaking force in N. Machines also accept `stitchPitchM`. Defaults of 4 N, 12 N and 0.004 m are assumptions. Tool settings currently stay with the receiving needle or machine on refill. The workshop reports puncture spacing, extension, estimated force and loss. Existing `joins` features retain their numeric extension paths. New `seamMechanics` and `contactEstimate` entries keep calculated forces separate from achieved touch geometry.

## Published measurement fit

[Jankoska and Demboski, 2017, Tables 1–2, pp. 70–71](https://revistaindustriatextila.ro/Industria%20Textila%2001_2017.pdf#page=71) ([DOI](https://doi.org/10.35530/IT.068.01.1278)) report KES-FB measurements of two wool/PES/Lycra samples conditioned at 20 ± 2 °C and 65 ± 2% RH. The reference records keep their reported thread counts, density, twist, linear density and roughness. The labels `kes_plain` and `kes_twill` identify these specimens alone. The blends' exact fractions, thickness, friction against Room objects, contact compliance, in-plane compression and transient response remain unknown.

For peak strain `E = EM / 100`, tensile linearity `L = LT` and force per width `P`, match both `C E + h E³ = P` and `C E² / 2 + h E⁴ / 4 = L P E / 2`. This gives `C = (2L−1)P/E` and `h = 2(1−L)P/E³`. The method requires 0.5 < L ≤ 1. The table's cN/cm convention implies a peak of 499.56–500.50 N/m from 2 WT / (L E). We use 500 N/m. The plot labels use gf/cm, which would give 490.33 N/m at 500 gf/cm, a 1.93% scale difference. Neither table supplies repeatability intervals. Small errors in L especially affect twill weft stiffness because 2L−1 is only 0.028.

The membrane uses the arithmetic mean of the two directional shear observations multiplied by 180/π to convert from per-degree to per-radian response. A single shear component cannot match both. Convert bending cN cm to N m by 1e−4. Couplings are unknown for these two materials and set to zero. The twist diagonal assumes a quarter of the geometric mean of the axial terms.

| Preset | Axial C, N/m | Axial h, N/m | Shear, N/m | Axial B, µN m | Areal mass, kg/m² |
| --- | --- | --- | --- | --- | --- |
| kes_plain | 2496.69, 660.91 | 4174143, 123304 | 79.56 | 7.7, 13.1 | 0.20 |
| kes_twill | 7692.31, 74.55 | 7766017, 73375 | 59.53 | 8.9, 18.8 | 0.25 |

The fit describes only the loading branch up to each published endpoint. No timing data identify the relaxation constants. Both measured profiles therefore leave internal relaxation and viscosity at zero. Air drag cannot supply the missing material loss.

## Results and limits

Run the following commands from the Room provider directory.

```sh
python3 textile_materials.py
PYTHONPATH=.:tests python3 -m unittest test_textile_materials test_textiles
node benchmarks/textile_calibration.mjs
node benchmarks/textile_cantilever.mjs KES
node benchmarks/textile_cantilever.mjs KES ramp
node benchmarks/textile_cantilever.mjs FAST ramp
node benchmarks/textile_cantilever.mjs reference
node benchmarks/textile_cantilever.mjs KES ramp jaw
node benchmarks/textile_cantilever.mjs FAST ramp jaw
```

The first command regenerates the browser module. Tests detect drift between Python and JavaScript. The calibration check exercises the real runtime law, integrates loading and unloading in 400 increments each and imposes deformation on 100 mm square triangular meshes.

| Coupon | Extension at 500 N/m | Work, model / published, J/m² | Energy returned, model / published | G, model / published, N/m |
| --- | --- | --- | --- | --- |
| Plain warp | 4.526% | 6.936 / 6.930 | 100 / 65.65% | 79.56 / 65.49 |
| Plain weft | 14.828% | 22.168 / 22.190 | 100 / 63.27% | 79.56 / 93.62 |
| Twill warp | 3.198% | 5.964 / 5.970 | 100 / 57.86% | 59.53 / 46.98 |
| Twill weft | 18.780% | 24.132 / 24.130 | 100 / 62.07% | 59.53 / 72.08 |

The largest loading work discrepancy was 0.10%. LT, EM and WT are related, so this measures fit consistency. The held-out resilience RT check **fails** by 34.35–42.14 percentage points. At 2° of prescribed shear the mesh energy gave 79.52 and 59.51 N/m. Under imposed curvature of 50 m⁻¹, total bending energy divided by the entire coupon area underestimated rigidity by 12.50%, 6.25% and 3.125% at 8, 16 and 32 intervals per direction. The free edge half-cells have no hinges. Finer prescribed meshes reduce that boundary error.

### Independent cantilever challenge

[Miguel et al., 2020, Tables 1–2](https://doi.org/10.18502/keg.v5i6.7060) provide paired KES bending rigidities and FAST bending lengths on different single and double fabrics. The [FAST geometry](https://eprints.whiterose.ac.uk/id/eprint/93388/7/CassidyFabric%252520Objective%252520Measurement%252520and%252520Drape.pdf#page=14) tests whether the leading edge reaches 41.5° at twice the measured bending length. The fixture uses that overhang, 25 mm width and two clamped rows. For each specimen we use the reported areal mass, thickness under light load and directional bending rigidity. The two instruments give very different rigidities for the same specimens. Unmeasured in-plane and rate terms use provisional cotton values. Bending coupling is zero and the twist coefficient is a quarter of the geometric mean. The control using FAST rigidity reuses a quantity derived from bending length. It is not an independent validation.

The slow trial increases gravity smoothly from zero to 9.81 m/s² over 0.5 s and holds for another 0.5 s. The table gives the mean free-edge angle from horizontal at 360 Hz with 16 passes and four or five intervals along the unsupported length. The maximum residual speed was 2.06 mm/s. The command without `ramp` drops the sample immediately into full gravity, recording angle, clamp error and speed after only 0.1 s at several rates.

| Sample | Reported FAST length, mm | KES-implied length, mm | KES input, 4 / 5 intervals | FAST input, 4 / 5 intervals |
| --- | ---: | ---: | ---: | ---: |
| Single warp | 4.4 | 16.87 | 4.55° / 4.37° | 53.89° / 51.60° |
| Single weft | 4.8 | 16.14 | 6.57° / 6.51° | 53.44° / 51.30° |
| Double warp | 5.7 | 22.17 | 3.82° / 3.67° | 56.64° / 54.34° |
| Double weft | 4.8 | 19.08 | 5.95° / 5.96° | 53.19° / 51.04° |

**Both comparisons fail.** KES rigidity gives much larger lengths via `(B / (ρ g))^(1/3)` than the reported FAST lengths. Method, reported units, and the difference between a laboratory overhang and the simulated clamp all need investigation. The simulated angles also depend on timestep, sampling time and resolution. Single warp with KES input and four intervals after 0.1 s reached 3.26° at 180 Hz, 4.63° at 360 Hz (both 16 passes), and 2.04° at 1440 Hz (64 passes). At the highest rate, the FAST control reached 53.47° but was still moving at 317 mm/s. A transient near the target could not establish an equilibrium fit.

### Separating clamp error from material error

A static control treats a strip as planar and inextensible under gravity. Set the nondimensional load to `A = ρ g L³ / B`, where L is the overhang. Integrate the tangent angle from tip to clamp using normalized distance t and `φ″(t) = −A t cos φ(t)`, with `φ′(0) = 0` and `φ(1) = 0`. Integrating the tangent gives the angle from the clamp to the tip. Using the bending length to infer B sets A to 8 and predicts 41.487°. A separate SciPy boundary-value calculation agreed with the midpoint shooting calculation to 0.00002° on these inputs. Agreement checks the numerical calculation only.

The default two-row fixture uses a full pitch between segment centres at the support. A rigid clamp prescribes the tangent at its edge. The first free segment's centre is half a pitch from that edge. The optional `jaw` fixture halves the hinge integration width there, doubling only the boundary rotational stiffness. Both fixtures use identical B and unchanged contact, mass and gravity. The jaw changes only the test fixture.

| Sample | Static strip KES / FAST | Rigid jaw KES, 4 / 5 intervals | Rigid jaw FAST, 4 / 5 intervals |
| --- | ---: | ---: | ---: |
| Single warp | 1.02° / 40.17° | 4.24° / 4.13° | 43.53° / 42.76° |
| Single weft | 1.51° / 39.53° | 6.12° / 3.53° | 43.08° / 42.21° |
| Double warp | 0.97° / 42.19° | 3.52° / 3.43° | 46.22° / 45.55° |
| Double weft | 0.91° / 39.53° | 2.99° / 3.09° | 42.95° / 42.11° |

The FAST control range shifted from 51.04–56.64° to 42.11–46.22°. The remaining difference from the static strip and the sensitivity of KES single weft to grid size preclude convergence claims. Even the independent planar calculation predicts only 0.91–1.51° using the reported KES values. Do not tune fabric stiffness to compensate for clamp geometry or an unresolved cross-instrument discrepancy.

## Fitting new material data

`python3 benchmarks/fit_textile.py < coupons.json` uses NumPy offline. Supply a JSON document with a `name`, `base` preset key, measurement `source` and one or both groups below. The output includes a `supply` object and separate diagnostic residuals. Unfitted values inherit the base and remain provisional.

- Each `membrane` sample contains three-element arrays `strain`, `resultantNPerM`, and `sigma` in the same units as the resultants. Use unloaded initial states and comparable rates. Fit instantaneous data with zero initial relaxed strain.
- Each `bending` sample has `curvaturePerM`, `momentN` and `sigma`. The third curvature is twice the mixed curvature. Moments per width have units of N. Only use measurements with all components known.
- Mark independent records `"holdout": true`. The fitter reports root mean square residual in supplied standard uncertainty units, component counts and the scaled condition number. Missing holdouts return null. Full-column-rank loading in several directions and at several amplitudes is required. The fitter enumerates the eight possible active sets of the nonnegative cubic coefficients and rejects nonpositive stiffness. Synthetic checks verify the fit code only.

Before qualifying a material, weigh multiple cut swatches, measure thickness under stated pressure and repeat warp, weft, biaxial and both bias load paths with simultaneous force and optical strain. Include reversal, fixed-strain holds and unloading at multiple rates. Measure moment versus curvature, independent cantilever lengths and supported drape silhouettes. Use inclines and pull tests against each contact substrate to separate static from sliding friction. Record conditioning, swatch orientation, uncertainty and sampling times. Reserve different swatches for validation. Require the load curve, returned energy, drift and drape errors to lie within independently established repeatability and measurement uncertainty. No physical pass threshold is inferred from the numerical test tolerances.
