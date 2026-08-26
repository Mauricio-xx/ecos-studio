#!/usr/bin/env python3
"""Stage 0b spike: drive LibreLane step-by-step via the Python API.

Proves the control model the ECOS LibreLane sidecar will use:
  - build the flow exactly like the CLI (meta.flow + substituting_steps)
  - run a contiguous step slice with flow.start(tag=, frm=, to=)
  - resume across a *separate process* by reusing the same run tag (state is
    auto-loaded from the latest state_out.json on disk)
  - emit an ordered JSONL event per completed step (the GUI-facing contract:
    ordinal, step id, dir, state view paths, a few metrics)

This is standalone (no ECOS code). Later it graduates into ecos/librelane-runtime/.
"""
import argparse, json, os, sys, time, glob

from librelane.config import Config
from librelane.flows import Flow, SequentialFlow


def log(msg):
    print(f"[driver] {msg}", file=sys.stderr, flush=True)


def emit(events_fp, obj):
    obj = {"ts": round(time.time(), 3), **obj}
    events_fp.write(json.dumps(obj) + "\n")
    events_fp.flush()


def build_flow(config_file, pdk, pdk_root, design_dir):
    meta = Config.get_meta(config_file)
    if meta is None or meta.flow is None:
        raise SystemExit(f"config {config_file} has no meta.flow")
    TargetFlow = Flow.factory.get(meta.flow)
    if TargetFlow is None:
        raise SystemExit(f"unknown flow {meta.flow!r}")
    if meta.substituting_steps is not None and issubclass(TargetFlow, SequentialFlow):
        TargetFlow = TargetFlow.Substitute(meta.substituting_steps)
    flow = TargetFlow(
        (config_file,),
        pdk=pdk,
        pdk_root=pdk_root,
        scl=None,
        pad=None,
        config_override_strings=[],
        design_dir=design_dir,
    )
    return meta, flow


def step_dirs(run_dir):
    out = []
    if not os.path.isdir(run_dir):
        return out
    for name in os.listdir(run_dir):
        head = name.split("-", 1)[0]
        if head.isdigit():
            out.append((int(head), name))
    return sorted(out)


def metrics_subset(step_dir):
    p = os.path.join(step_dir, "state_out.json")
    if not os.path.isfile(p):
        return None, {}
    try:
        st = json.load(open(p))
    except Exception:
        return False, {}
    m = st.get("metrics", {}) or {}
    keep = {k: m[k] for k in list(m)[:4]} if isinstance(m, dict) else {}
    views = [k for k, v in st.items() if k != "metrics" and v]
    return {"views": views}, keep


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--pdk", default="ihp-sg13g2")
    ap.add_argument("--pdk-root", required=True)
    ap.add_argument("--design-dir", default=None)
    ap.add_argument("--tag", required=True)
    ap.add_argument("--from", dest="frm", default=None)
    ap.add_argument("--to", dest="to", default=None)
    ap.add_argument("--events", default=None)
    ap.add_argument("--list-steps", action="store_true")
    args = ap.parse_args()

    meta, flow = build_flow(args.config, args.pdk, args.pdk_root, args.design_dir)
    ids = [s.id for s in flow.Steps]

    if args.list_steps:
        for i, sid in enumerate(ids, 1):
            print(f"{i:02d}\t{sid}")
        log(f"flow={meta.flow} steps={len(ids)}")
        return 0

    events_fp = open(args.events, "a") if args.events else sys.stderr
    run_dir = os.path.abspath(
        os.path.join(flow.design_dir, "runs", args.tag)
    )
    before = {n for _, n in step_dirs(run_dir)}
    emit(events_fp, {"type": "slice_start", "tag": args.tag, "frm": args.frm,
                     "to": args.to, "pdk": args.pdk, "dirs_before": len(before)})
    log(f"slice start tag={args.tag} frm={args.frm} to={args.to} (had {len(before)} step dirs)")

    t0 = time.time()
    try:
        flow.start(tag=args.tag, frm=args.frm, to=args.to, with_initial_state=None)
    except Exception as e:
        emit(events_fp, {"type": "error", "error": f"{type(e).__name__}: {e}"})
        log(f"FLOW ERROR: {type(e).__name__}: {e}")
        return 4

    after = step_dirs(run_dir)
    new = [(o, n) for o, n in after if n not in before]
    for ordinal, name in new:
        sd = os.path.join(run_dir, name)
        state, mets = metrics_subset(sd)
        sid = name.split("-", 1)[1] if "-" in name else name
        emit(events_fp, {"type": "step", "ordinal": ordinal, "id": sid,
                         "dir": name, "state": state, "metrics": mets})
    emit(events_fp, {"type": "slice_done", "tag": args.tag,
                     "new_steps": len(new),
                     "first_ordinal": new[0][0] if new else None,
                     "last_ordinal": new[-1][0] if new else None,
                     "seconds": round(time.time() - t0, 1)})
    log(f"slice done: {len(new)} new steps "
        f"[{new[0][0] if new else '-'}..{new[-1][0] if new else '-'}] "
        f"in {time.time()-t0:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
