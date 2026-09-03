"""Floorplan observation surface: geometry, utilization, and the earliest
(pre-placement, pre-parasitics) timing estimate."""
from __future__ import annotations

from typing import Any

from ..base import (
    BLOCKER, INFO, WARN,
    Diagnostic, StageObservation, meta_float, meta_int,
)

STAGE = "floorplan"

# Utilization above this leaves too little whitespace for the router to
# recover from congestion; the packaged prompts warn about the same region.
UTILIZATION_WARN = 0.80


def from_metadata(metadata: dict[str, Any]) -> StageObservation:
    metrics = {
        "setup_wns": meta_float(metadata, "floorplan__timing__setup__ws"),
        "setup_tns": meta_float(metadata, "floorplan__timing__setup__tns"),
        "hold_wns": meta_float(metadata, "floorplan__timing__hold__ws"),
        "core_area": meta_float(metadata, "floorplan__design__core__area"),
        "die_area": meta_float(metadata, "floorplan__design__die__area"),
        "utilization": meta_float(metadata, "floorplan__design__instance__utilization"),
        "stdcell_utilization": meta_float(
            metadata, "floorplan__design__instance__utilization__stdcell"),
        "instance_count": meta_int(metadata, "floorplan__design__instance__count"),
        "macro_count": meta_int(metadata, "floorplan__design__instance__count__macros"),
        "flow_errors": meta_int(metadata, "floorplan__flow__errors__count"),
    }
    return StageObservation(STAGE, metrics, _diagnose(metrics))


def _diagnose(m: dict[str, Any]) -> list[Diagnostic]:
    out: list[Diagnostic] = []
    if m["setup_wns"] is None:
        out.append(Diagnostic(BLOCKER, "FP_NO_TIMING",
                              "no floorplan timing in metadata -- stage did not complete"))
        return out
    if m["flow_errors"]:
        out.append(Diagnostic(WARN, "FP_FLOW_ERRORS",
                              f"{m['flow_errors']} flow error(s) logged during floorplan"))
    util = m["utilization"]
    if util is not None and util > UTILIZATION_WARN:
        out.append(Diagnostic(WARN, "FP_UTIL_HIGH",
                              f"utilization {util:.2f} > {UTILIZATION_WARN:.2f}: "
                              "downstream congestion risk; consider lowering "
                              "CORE_UTILIZATION or relaxing CORE_MARGIN"))
    if m["hold_wns"] is not None and m["hold_wns"] < 0:
        out.append(Diagnostic(INFO, "FP_HOLD_NEG",
                              "negative hold slack at floorplan is expected pre-CTS; "
                              "judge it after clock-tree synthesis"))
    if m["macro_count"]:
        out.append(Diagnostic(INFO, "FP_HAS_MACROS",
                              f"{m['macro_count']} macro(s): floorplan geometry also "
                              "fixes macro placement for the whole branch"))
    return out
