# Accepted-source archival and physical owner input union
Exact operational source side `c0b9b9de7e6712cfe9e367e7784cabf259292fc4` merges the archived asynchronous accepted-source change `8ddb880b198da9ce7b15bee1064fcb8d6624e06f` with actual deployed owner raw-touch source `7cf21c8139efaa4c94a3ae0414bcf76bcde0cadd` via exact shared preimage.

All four paths three-way merged cleanly. The actual previously tested archive helper is byte-identical to the original archival side. No changes to the live owner raw worker, CSS overlay removal, phone input, model configuration or other services. The archive test harness now uses a bounded wall-clock wait for asynchronous compression instead of a fixed event-loop iteration count; production code is unchanged.

Targeted qualification: archive asynchronous source lifecycle3/3; authenticated reservation and exact source custody4/4; real authenticated physical owner HTTP input and control handoff1/1. Exact source is prepared, not deployed. Activate only at actual owner-approved paused/idle boundary.

The canonical branch retains independent source changes; the exact operational mixed bytes are attached by this merge. 
