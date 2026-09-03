# Skill: placement

| | |
|---|---|
| **Stage** | placement (make target: `place`) |
| **Pipeline position** | 2 of 4 — consumes floorplan geometry, feeds CTS and routing |
| **Actions** | `PLACE_DENSITY_LB_ADDON`, `GPL_TIMING_DRIVEN`, `CELL_PAD_IN_SITES_GLOBAL_PLACEMENT`, `SLEW_MARGIN` |
| **Observations** | post-detailed-place setup/hold, utilization, estimated wirelength, power |
| **Branch cost** | high — re-runs CTS and routing downstream |

## Role

Global placement (with optional timing-driven mode), resizing/buffering
repair, and detailed placement. This stage decides where the wires will
have to go: its estimated-wirelength observation is the earliest usable
congestion predictor in the flow.

## Operating notes

- `PLACE_DENSITY_LB_ADDON` and `CELL_PAD_IN_SITES_GLOBAL_PLACEMENT` pull
  the same lever (placement slack) from two directions; moving both in one
  proposal makes the outcome unattributable — `actions.proposal_risk()`
  flags it.
- The TNS/WNS shape diagnostic tells you which lever fits: broad
  violations (`PL_TNS_BROAD`) respond to density/padding; a few dominant
  paths (`PL_WNS_DOMINANT`) want timing-driven mode — or an upstream
  branch, which is the Judge's call.
- `SLEW_MARGIN` over-fixes transitions ahead of CTS; it trades area/power
  for downstream timing robustness.

## Diagnostics emitted

`PL_NO_TIMING` (blocker) · `PL_FLOW_ERRORS` (warn) · `PL_TNS_BROAD` (info)
· `PL_WNS_DOMINANT` (info)
