#!/usr/bin/env bash
set -uo pipefail
SCRATCH=/tmp/claude-30034/-home-montanares-git-ecos-studio/2bfc7387-8774-484e-80bb-c5709647e819/scratchpad
TPL=/home/montanares/git/ihp-sg13g2-librelane-template
CFG=$TPL/librelane/config.yaml
PDKR=/home/montanares/git/IHP-Open-PDK
DRV=$SCRATCH/librelane_driver.py
EV=$SCRATCH/events.jsonl
TAG=SPIKE_0b

cd "$TPL" || exit 1
rm -rf "librelane/runs/$TAG" "$EV"
echo "=== clean start, tag=$TAG @ $(date +%T) ==="

echo "=== PROCESS 1: slice A (.. -> OpenROAD.Floorplan) ==="
nix-shell --run "python3 $DRV --config $CFG --pdk ihp-sg13g2 --pdk-root $PDKR --tag $TAG --to OpenROAD.Floorplan --events $EV"
rc1=$?
echo "process1 rc=$rc1 @ $(date +%T)"
[ $rc1 -ne 0 ] && { echo "ABORT: slice A failed"; exit $rc1; }

echo "=== PROCESS 2 (separate process): slice B (OpenROAD.DumpRCValues -> OpenROAD.GeneratePDN), resumes from disk state ==="
nix-shell --run "python3 $DRV --config $CFG --pdk ihp-sg13g2 --pdk-root $PDKR --tag $TAG --from OpenROAD.DumpRCValues --to OpenROAD.GeneratePDN --events $EV"
rc2=$?
echo "process2 rc=$rc2 @ $(date +%T)"

echo "=== RESULT ==="
echo "run dir step count: $(ls librelane/runs/$TAG | grep -cE '^[0-9]+-')"
echo "final state present in run: $(ls librelane/runs/$TAG/*/state_out.json 2>/dev/null | wc -l) step states"
echo "=== events.jsonl (slice_done + step ordinals) ==="
grep -E '"type": "slice_done"|"type": "slice_start"|"type": "error"' "$EV"
echo "--- step ordinals emitted ---"
python3 -c "import json,sys; [print(o['ordinal'], o['id']) for o in (json.loads(l) for l in open('$EV')) if o.get('type')=='step']"
echo "rc2=$rc2"
exit $rc2
