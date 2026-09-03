# Skill: floorplan

| | |
|---|---|
| **Stage** | floorplan (make targets: `synth`, `floorplan`) |
| **Pipeline position** | 1 of 4 — every downstream stage builds on this geometry |
| **Actions** | `CORE_UTILIZATION`, `CORE_ASPECT_RATIO`, `CORE_MARGIN` |
| **Observations** | die/core area, utilization, instance/macro counts, earliest setup/hold estimate |
| **Branch cost** | highest — a floorplan branch re-runs the entire flow |

## Role

Derives the die and core area (utilization-driven), places macros, inserts
tap/endcap cells, builds the power grid, and runs the earliest
timing-repair pass. The geometry chosen here bounds what placement and
routing can achieve on the whole branch.

## Operating notes

- `CORE_UTILIZATION` is the highest-leverage knob in the whole space, and
  the highest-risk: packing too tight produces congestion that no
  downstream stage recovers from (the classic failure is a GRT congestion
  abort three stages later). `actions.proposal_risk()` flags one-step
  moves larger than half the knob's range.
- Timing observed here is estimated without placement or parasitics —
  treat it as a trend signal, not a target. Negative hold before CTS is
  normal (`FP_HOLD_NEG`).
- Aspect ratio and margin reshape rather than resize: use them when
  congestion is directional (one axis / periphery) rather than global.

## Diagnostics emitted

`FP_NO_TIMING` (blocker) · `FP_FLOW_ERRORS` (warn) · `FP_UTIL_HIGH` (warn)
· `FP_HOLD_NEG` (info) · `FP_HAS_MACROS` (info)
