# Reproduce the exact motion bank

The evidence ZIP contains the selected inputs, the complete current qualification, an offline replay report, and the source archive used for that qualification. The source commit is `b76b605ce130729d9973910042efc43f9972b24b`. The final local run used Python 3.12.16, NumPy 2.5.5, and MuJoCo 3.17.0. A run in another environment must retain its own runtime identity and results.

## Prepare the saved source

Extract `Spider-All-Motions-Evidence.zip`, then run these commands from its `evidence/1-final-run` directory:

```bash
mkdir -p source
tar -xzf qualification-source-b76b605.tar.gz -C source
python3.12 -m venv .venv
.venv/bin/python -m pip install -r source/tools/spider_sim/requirements.txt

SPIDER_PYTHON=.venv/bin/python
SPIDER_SOURCE=source/tools/spider_sim
SPIDER_RUNS=run-inputs
```

The source archive includes the firmware headers, packer, factory reference, profiles, and simulator. Its `source-manifest.json` identifies every source file by SHA-256. The ZIP's outer manifest identifies every delivered file. Original winning inputs retain their actual historical source and selection provenance; they are not rewritten as a new optimizer run.

## Assemble and qualify all sixteen actions

The following Bash array keeps the action selection and compression identical for both exports:

```bash
spider_options=(
  --skills
  "$SPIDER_RUNS/all-motion-travel-selected-v18-59c4bcf0"
  "$SPIDER_RUNS/all-motion-named-v7"
  "$SPIDER_RUNS/reconstructed-historical-jump-v7"
  "$SPIDER_RUNS/sleep-selected-action-v9-1e84d118"
  "$SPIDER_RUNS/stand-selected-action-v13-d8614e40"
  --action-source "sleep=$SPIDER_RUNS/sleep-selected-action-v9-1e84d118"
  --action-source "stand=$SPIDER_RUNS/stand-selected-action-v13-d8614e40"
  --frame-ms 20
  --max-error-deg 1
  --action-error forward=2
  --action-error backward=2
  --action-error shift_left=2
  --action-error shift_right=2
  --action-error turn_left=2
  --action-error turn_right=2
  --workers 4
)

"$SPIDER_PYTHON" "$SPIDER_SOURCE/export_bank.py" \
  "$SPIDER_RUNS/all-motion-travel-selected-v18-59c4bcf0" \
  reproduced-all16.mb01 "${spider_options[@]}"
```

The saved complete candidate has 475 frames and a packed-byte SHA-256 of `382f44ce8c0876bda2553f0686d68b74bcbb844f38ec976d55c85764cddd842c`. Jump remains unqualified. The complete export is therefore expected to return a failed qualification, save its candidate and evidence, and produce no installable sixteen-action bank. Use a fresh output stem so a historical bank cannot be mistaken for the new result.

For a quick assembly check without physics or an installable file, append `--inspect-only` to the same command. An inspection result is not a qualification.

## Reproduce the fifteen-action subset

This command rechecks the exact programs on all five training and eight verification conditions, each at both integration steps. Stand also preserves the actual lie, sleep, dance 2, and dance 3 terminal states before each recovery.

```bash
"$SPIDER_PYTHON" "$SPIDER_SOURCE/export_bank.py" \
  "$SPIDER_RUNS/all-motion-travel-selected-v18-59c4bcf0" \
  reproduced-qualified15.mb01 "${spider_options[@]}" \
  --actions forward backward shift_left shift_right turn_left turn_right \
  stand lie sleep hello fighting pushup dance1 dance2 dance3
```

The delivered subset reused the identical passing component results from the complete run after verifying every program, model, runtime, suite, and stand-start dependency. Its qualification receipt records that proof. The command above offers an independent physical rerun of the same fifteen programs.

## Rebuild the complete offline replay

```bash
"$SPIDER_PYTHON" "$SPIDER_SOURCE/all_motion_report.py" reproduced-all16.mb01 \
  --group training --case known-v2-low-output --resolution fine
```

The viewer includes an animation only when its fresh replay agrees with the stored physical measurements. It retains failed jump evidence alongside passing actions.

## Scope of the evidence

The complete current qualification, all exact program definitions, and the selected input configurations and states are included locally. The older named optimizer round files and some detailed jump histories remain in the preserved native Mac runs; the local jump archive lists those omissions and the comprehensive native archive's path and hash. The selected jump input is explicitly reconstructed from a verified historical winner and exact program bytes, with optimizer resumption disabled.

These tools generate files and simulate motion. They do not contact the spider. Hardware performance remains unverified, and the model's geometry, actuator response, and carpet properties remain unmeasured assumptions. The inspected training and verification conditions are reused regression cases, not blind field validation.
