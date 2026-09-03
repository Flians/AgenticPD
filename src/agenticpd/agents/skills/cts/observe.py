"""CTS observation surface: clock skew, the buffer cost of the tree, and the
first timing reading with a real (propagated) clock."""
from __future__ import annotations

from typing import Any

from ..base import (
    BLOCKER, INFO, WARN,
    Diagnostic, StageObservation, meta_float, meta_int,
)

STAGE = "cts"

# Hold-buffer count beyond this fraction of all instances signals the repair
# pass is fighting the tree instead of trimming it.
HOLD_BUFFER_WARN_FRACTION = 0.05


def from_metadata(metadata: dict[str, Any]) -> StageObservation:
    metrics = {
        "setup_wns": meta_float(metadata, "cts__timing__setup__ws"),
        "setup_tns": meta_float(metadata, "cts__timing__setup__tns"),
        "hold_wns": meta_float(metadata, "cts__timing__hold__ws"),
        "clock_skew_setup": meta_float(metadata, "cts__clock__skew__setup"),
        "clock_skew_hold": meta_float(metadata, "cts__clock__skew__hold"),
        "hold_buffer_count": meta_int(metadata, "cts__design__instance__count__hold_buffer"),
        "setup_buffer_count": meta_int(metadata, "cts__design__instance__count__setup_buffer"),
        "instance_count": meta_int(metadata, "cts__design__instance__count"),
        "utilization": meta_float(metadata, "cts__design__instance__utilization"),
        "total_power": meta_float(metadata, "cts__power__total"),
        "flow_errors": meta_int(metadata, "cts__flow__errors__count"),
    }
    return StageObservation(STAGE, metrics, _diagnose(metrics))


def _diagnose(m: dict[str, Any]) -> list[Diagnostic]:
    out: list[Diagnostic] = []
    if m["setup_wns"] is None:
        out.append(Diagnostic(BLOCKER, "CTS_NO_TIMING",
                              "no CTS timing in metadata -- stage did not complete"))
        return out
    if m["flow_errors"]:
        out.append(Diagnostic(WARN, "CTS_FLOW_ERRORS",
                              f"{m['flow_errors']} flow error(s) logged during CTS"))
    hold_buf, total = m["hold_buffer_count"], m["instance_count"]
    if hold_buf and total and hold_buf / total > HOLD_BUFFER_WARN_FRACTION:
        out.append(Diagnostic(WARN, "CTS_HOLD_BUFFER_BLOAT",
                              f"{hold_buf} hold buffers ({hold_buf / total:.1%} of all "
                              "instances): repair is fighting the tree; consider "
                              "cluster size/diameter before more slack margin"))
    if (m["clock_skew_setup"] is not None and m["setup_wns"] < 0
            and m["clock_skew_setup"] > abs(m["setup_wns"])):
        out.append(Diagnostic(INFO, "CTS_SKEW_DOMINANT",
                              f"setup skew {m['clock_skew_setup']:.3g} exceeds |WNS| "
                              f"{abs(m['setup_wns']):.3g}: tree balance, not logic "
                              "depth, bounds this branch's timing"))
    return out
