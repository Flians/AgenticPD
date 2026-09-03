# Skill: routing

| | |
|---|---|
| **Stage** | routing (make targets: `grt`, `route`, `finish` — merged GR+DR+signoff) |
| **Pipeline position** | 4 of 4 — last decision point, produces the reported metric |
| **Actions** | `GRT_SETUP_SLACK_MARGIN`, `GRT_TNS_END_PERCENT` |
| **Observations** | three layers: GR (search proxy) / DR (convergence health) / signoff (reported) |
| **Branch cost** | lowest — inherits all upstream stages via checkpoint reuse |

## Role

Global route, the post-GR repair pass, detailed route, and signoff
extraction, merged into one stage. The GR-layer WNS is the in-loop search
objective (the GR-proxy protocol); the signoff layer is what gets
reported. Under the default protocol the DR/signoff layers are populated
only on the final incumbent (every node under `--dr-every-node`).

## Operating notes

- This is the cheapest branch in the tree (everything upstream is
  inherited), so it is the natural first probe when the Judge suspects a
  routing-local bottleneck.
- The DR DRC trajectory is the stage's health signal:
  `RT_DRC_CONVERGED` is fine; `RT_DRC_STALLED` (no progress across three
  iterations with violations remaining) means the configuration is likely
  unroutable — the fix is upstream (utilization, density), not more
  routing-knob pressure. `flow/watchdog.py` is a library component that
  can make this call on live detailed-route runs (not enabled by the
  default entry point).
- `RT_PROXY_GAP` reports signoff-minus-GR WNS per node, making the proxy
  error observable wherever both layers exist.

## Diagnostics emitted

`RT_NO_TIMING` (blocker) · `RT_DRC_UNRESOLVED` (blocker) ·
`RT_DRC_STALLED` (warn) · `RT_ANTENNA` (warn) · `RT_DRC_CONVERGED` (info)
· `RT_PROXY_GAP` (info)
