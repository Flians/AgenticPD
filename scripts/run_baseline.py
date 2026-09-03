"""Run the ORFS-default baseline for a design — no LLM involved.

This is exactly what AgenticPD's node 0 does at the start of every session
(the ORFS-default baseline every tree node is compared against): the four
stage groups run in order with an EMPTY parameter env, so every knob keeps
its ORFS/config.mk default, and the per-stage WNS plus the post-route
signoff WNS are printed at the end.

Use it to (a) verify the ORFS backend works before spending LLM tokens, and
(b) obtain the reference WNS for a new design/platform.

    python3 scripts/run_baseline.py gcd ./designs/sky130hd/gcd/config.mk \\
        [--platform sky130hd] [--flow-variant baseline_check]
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

ORFS_ROOT = ROOT / "third_party" / "OpenROAD-flow-scripts" / "flow"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("design")
    ap.add_argument("design_config")
    ap.add_argument("--platform", default="sky130hd")
    ap.add_argument("--orfs-root", type=Path, default=ORFS_ROOT)
    ap.add_argument("--flow-variant", default="agenticpd_baseline",
                    help="ORFS FLOW_VARIANT for this run (its results dir is "
                         "cleaned first)")
    ap.add_argument("--grt-only", action="store_true",
                    help="stop routing at global route (faster; GR-stage WNS)")
    args = ap.parse_args()

    from agenticpd.flow.orfs import STAGE_ORDER, ORFSRunError, ORFSRunner, wns

    runner = ORFSRunner(
        orfs_root=args.orfs_root,
        design_config=args.design_config,
        platform=args.platform,
        design=args.design,
        grt_only=args.grt_only,
    )
    runner.clean(args.flow_variant)
    scratch = ROOT / "workspace" / "baseline_runs" / args.flow_variant
    scratch.mkdir(parents=True, exist_ok=True)

    stage_wns: dict[str, float | None] = {}
    t0 = time.monotonic()
    for stage in STAGE_ORDER:
        t = time.monotonic()
        try:
            metadata = runner.run_stage(
                stage=stage, flow_variant=args.flow_variant,
                env={}, iteration_dir=scratch)
        except ORFSRunError as e:
            print(f"\n[{stage}] FAILED: {e}")
            sys.exit(1)
        stage_wns[stage] = wns(metadata["metadata"], stage, runner.stage_wns_key)
        print(f"[{stage}] done in {(time.monotonic() - t) / 60:.1f} min, "
              f"WNS = {stage_wns[stage]}")

    obj = "GR-stage WNS" if args.grt_only else "post-route (post-DRT) WNS"
    print(f"\nbaseline {obj} for {args.design}/{args.platform}: "
          f"{stage_wns['routing']}  "
          f"(total {(time.monotonic() - t0) / 60:.1f} min)")


if __name__ == "__main__":
    main()
