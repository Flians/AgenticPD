"""Routing observation surface, in three layers:

- **GR** (global route): the in-loop search signal (the paper's proxy
  objective) -- timing with routed-topology estimates;
- **DR** (detailed route): convergence health -- the per-iteration DRC
  trajectory, final violations, wirelength/vias;
- **signoff** (`finish`): post-DR extracted timing, the reported metric.

In the default GR-proxy protocol only the GR layer is populated during the
search; DR/signoff layers appear on the final incumbent (or on every node
under ``--dr-every-node``)."""
from __future__ import annotations

from typing import Any

from ..base import (
    BLOCKER, INFO, WARN,
    Diagnostic, StageObservation, meta_float, meta_int, meta_series,
)

STAGE = "routing"


def from_metadata(metadata: dict[str, Any]) -> StageObservation:
    metrics = {
        # GR layer: the search proxy.
        "gr_setup_wns": meta_float(metadata, "globalroute__timing__setup__ws"),
        "gr_setup_tns": meta_float(metadata, "globalroute__timing__setup__tns"),
        "gr_hold_wns": meta_float(metadata, "globalroute__timing__hold__ws"),
        "gr_clock_skew_setup": meta_float(metadata, "globalroute__clock__skew__setup"),
        "gr_antenna_nets": meta_int(metadata, "globalroute__antenna__violating__nets"),
        # DR layer: convergence health.
        "dr_drc_errors": meta_int(metadata, "detailedroute__route__drc_errors"),
        "dr_drc_trajectory": meta_series(metadata, "detailedroute__route__drc_errors") or None,
        "dr_wirelength": meta_float(metadata, "detailedroute__route__wirelength"),
        "dr_vias": meta_int(metadata, "detailedroute__route__vias"),
        "dr_antenna_nets": meta_int(metadata, "detailedroute__antenna__violating__nets"),
        # Signoff layer: the reported metric.
        "signoff_setup_wns": meta_float(metadata, "finish__timing__setup__ws"),
        "signoff_setup_tns": meta_float(metadata, "finish__timing__setup__tns"),
        "signoff_hold_wns": meta_float(metadata, "finish__timing__hold__ws"),
        "signoff_power_total": meta_float(metadata, "finish__power__total"),
        "signoff_instance_area": meta_float(metadata, "finish__design__instance__area"),
    }
    return StageObservation(STAGE, metrics, _diagnose(metrics))


def _diagnose(m: dict[str, Any]) -> list[Diagnostic]:
    out: list[Diagnostic] = []
    if m["gr_setup_wns"] is None and m["signoff_setup_wns"] is None:
        out.append(Diagnostic(BLOCKER, "RT_NO_TIMING",
                              "neither GR nor signoff timing in metadata -- "
                              "routing did not complete"))
        return out

    traj = m["dr_drc_trajectory"]
    if traj:
        if traj[-1] > 0:
            out.append(Diagnostic(BLOCKER, "RT_DRC_UNRESOLVED",
                                  f"detailed route ended with {int(traj[-1])} DRC "
                                  f"violation(s) after {len(traj)} iterations -- "
                                  "not signoff-clean"))
        elif len(traj) >= 3 and traj[0] > 0:
            out.append(Diagnostic(INFO, "RT_DRC_CONVERGED",
                                  f"DRC violations {int(traj[0])} -> 0 over "
                                  f"{len(traj)} DR iterations"))
        # A stalled tail (no progress over the last 3 iterations while
        # violations remain) is the signature the optional DRT watchdog
        # (flow/watchdog.py) acts on.
        if len(traj) >= 4 and traj[-1] > 0 and traj[-1] == traj[-2] == traj[-3]:
            out.append(Diagnostic(WARN, "RT_DRC_STALLED",
                                  f"DRC count stuck at {int(traj[-1])} for the last "
                                  "3 DR iterations: likely unroutable under this "
                                  "configuration; branch upstream rather than re-tune "
                                  "routing knobs"))

    if m["dr_antenna_nets"]:
        out.append(Diagnostic(WARN, "RT_ANTENNA",
                              f"{m['dr_antenna_nets']} antenna-violating net(s) "
                              "after detailed route"))

    if m["gr_setup_wns"] is not None and m["signoff_setup_wns"] is not None:
        gap = m["signoff_setup_wns"] - m["gr_setup_wns"]
        out.append(Diagnostic(INFO, "RT_PROXY_GAP",
                              f"signoff WNS - GR WNS = {gap:+.4g} on this node "
                              "(GR estimate vs. extracted post-DR timing)"))
    return out
