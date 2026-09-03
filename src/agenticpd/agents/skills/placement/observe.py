"""Placement observation surface: post-detailed-place timing, density, and
the estimated-wirelength signal that anticipates routing pressure."""
from __future__ import annotations

from typing import Any

from ..base import (
    BLOCKER, INFO, WARN,
    Diagnostic, StageObservation, meta_float, meta_int,
)

STAGE = "placement"


def from_metadata(metadata: dict[str, Any]) -> StageObservation:
    metrics = {
        "setup_wns": meta_float(metadata, "detailedplace__timing__setup__ws"),
        "setup_tns": meta_float(metadata, "detailedplace__timing__setup__tns"),
        "hold_wns": meta_float(metadata, "detailedplace__timing__hold__ws"),
        "utilization": meta_float(metadata, "detailedplace__design__instance__utilization"),
        "stdcell_utilization": meta_float(
            metadata, "detailedplace__design__instance__utilization__stdcell"),
        "estimated_wirelength": meta_float(
            metadata, "detailedplace__route__wirelength__estimated"),
        "instance_count": meta_int(metadata, "detailedplace__design__instance__count"),
        "total_power": meta_float(metadata, "detailedplace__power__total"),
        "flow_errors": meta_int(metadata, "detailedplace__flow__errors__count"),
    }
    return StageObservation(STAGE, metrics, _diagnose(metrics))


def _diagnose(m: dict[str, Any]) -> list[Diagnostic]:
    out: list[Diagnostic] = []
    if m["setup_wns"] is None:
        out.append(Diagnostic(BLOCKER, "PL_NO_TIMING",
                              "no detailed-place timing in metadata -- stage did not complete"))
        return out
    if m["flow_errors"]:
        out.append(Diagnostic(WARN, "PL_FLOW_ERRORS",
                              f"{m['flow_errors']} flow error(s) logged during placement"))
    if m["setup_wns"] < 0 and m["setup_tns"] is not None and m["setup_tns"] < 0:
        # Rough shape signal: TNS spread across many paths responds to density/
        # padding knobs; a single dominant path usually needs upstream help.
        spread = abs(m["setup_tns"]) / max(abs(m["setup_wns"]), 1e-12)
        if spread > 50:
            out.append(Diagnostic(INFO, "PL_TNS_BROAD",
                                  f"TNS/WNS ratio {spread:.0f}: violations are broad; "
                                  "density/padding knobs act on the whole tail"))
        else:
            out.append(Diagnostic(INFO, "PL_WNS_DOMINANT",
                                  f"TNS/WNS ratio {spread:.0f}: few dominant critical "
                                  "paths; consider timing-driven mode or an upstream "
                                  "(floorplan) branch"))
    return out
