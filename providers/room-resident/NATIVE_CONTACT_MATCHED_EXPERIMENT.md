# Matched actual enrolled contact-convergence tests

A one-shot local-only diagnostic captured an owner-validated native
wardrobe proposal from the actual active service. It consumed its
explicit five-minute arm and retained no live state mutations.
The diagnostic artifact was removed after the three bounded tests.

Exact identities for all three replays:
- input SHA-256: e4fdf2a098df52e7a3b47596d86d92bb588496ea56609de633148bd596930f7a
- accepted parent SHA-256: fc957bca834d688ac923e3c5e572d0e24e6ae0040ec1789bba8cb36bc6bc4692
- actual source native kernel 43f0556b147bc09d6a263dac32759e38a89cf6d81998cb23c2f2fa4396888924
- 1/30 s requested, seq0 fresh, actual enrolled 7,920 + 33,024
  triangles; exact skin p/prev/order, 58 colliders, zero handles/fine.
- Actual local Mac CPU, same worker/input and restored exact parent
  verified before each candidate. Each trial capped at 60 seconds
  including initialization, no new rental; no isolated candidate was
  committed. Low-priority processes shared Mac with ordinary live work.

| Arm | Setup s | Wall s | Native trials | Nonpositive-gain leaves | Largest nonpositive trial end fraction |
|---|---:|---:|---:|---:|---:|
| Baseline |1.687|60.137|269|59|0.2578125|
| Reduced descent projected search |1.859|60.143|292|47|0.21875|
| Skin-normal velocity reconciliation |1.993|60.093|274|59|0.2734375|

All three reached the complete attempt deadline. There was no full
provisional numerical candidate, no independent clearance endpoint,
and no accepted physical time. A trial end fraction is only a diagnostic:
earlier attempts can be rewound and the body/cloth commit requires the
entire mutually validated interval. Do not report it as accepted time.

Baseline binary SHA 7984f1617d39100649a5536bdbd3f96e53a503f56542be741a817aeffb37737b;
projected-search binary 6461978f2261604d7717d3bfbfaed6a361c6d73c8e18352fa9ac9dd7c4fdd54f;
skin-normal binary 2e6ef2c578df5d86297208e13d893c9f33f8b4fc828a148b956159829da9765a.

## Interpretation

Reduced material quotient: 69 actual backtracking arms, only two
improved signed gain, none resolved it. 67 worsened it, including
+0.00010990818 to +0.00011860962 J in the initial small leaf and
+2.53873079 to +7.09838865 J over a larger horizon. Do not deploy.

The separate portable skin-normal test leaves full position projection
unchanged. It accumulates a shadow displacement offset on the actual
cloth contact weights. For a verified skin contact with relative
normal displacement v_n, its inelastic momentum impulse is
max(0,-v_n)/(effective inverse mass * dt). The numerical separation
depth minus that physical normal displacement is tracked separately and
applied to the velocity-encoding previous coordinates only after the
complete geometric sweep. Existing tangential Coulomb correction stays
unchanged. Body work uses the actual normal impulse plus the original
tangent, not the artificial separation depth. This scoped experiment
does not reconcile cloth self, cross, capsule or rigid projections.
It is **not** a production implementation and was never activated.

All 274 trials had skin corrections, 158 decreased affected-node
kinetic energy; per-trial kinetic change ranged -35.557 to +3.459 µJ.
The corrected arm was not an accepted whole interval and is not a
substantial convergence gain. It does not establish that a larger
normal velocity coefficient or blanket drag would help.

The actual problem needs a coupled contact/material numerical design:
separate geometric stabilization from physically accounted velocity
impulses across the complete contacting set; enforce clearance and
signed total work together. Existing full-interval proof cannot safely
publish a partial native prefix as an accepted body endpoint.

Minimal aggregate trace SHA-256:
- baseline: 6330db0b2548e4592b326b583405d9ae1985fe21dfa211814ef13a3ac92fa936
- projected: f50d1d26a13996b8b7b91968ae901d8a8ab5a3181c9cf0f7e1cd1a79d2396bbc
- skin normal: 4eb79d038db257001219f1ad29487f39b2e75199cf4535559b60678d91af2a15

No real acceptance, no performance claim, no operational source change.

## Reproduction

Use the committed one-shot capture (8cf6cf34), with the owner's approval and one private local arm. Preserve the exact release manifest and binary before copying the provider into an isolated checkout. The private capture is not repository content. Run `benchmarks/replay-live-native-proposal.py --provider <isolated-provider> --capture <private-packet> --manifest <exact-baseline-manifest> --output <new-private-directory> --binary <exact-binary> --binary-sha256 <verified-sha> --mode baseline` and separately `--mode projected` or `--mode skin-normal` with the corresponding verified experimental binary. The driver verifies asset/input/parent hashes, restores the same body frame and history through the actual native worker, caps the entire attempt at 60 seconds, performs a detached endpoint clearance audit if a numerical candidate returns, and rejects it back to the exact parent. No durable commit or private content enters the repository. Remove the original private packet after the approved test; preserve aggregate receipts and exact code.
