# Skill: cts

| | |
|---|---|
| **Stage** | cts (make target: `cts`) |
| **Pipeline position** | 3 of 4 — first stage with a real (propagated) clock |
| **Actions** | `CTS_CLUSTER_SIZE`, `CTS_CLUSTER_DIAMETER`, `SETUP_SLACK_MARGIN`, `TNS_END_PERCENT` |
| **Observations** | setup/hold with propagated clock, clock skew, buffer counts, power |
| **Branch cost** | moderate — preserves floorplan+placement, re-runs routing |

## Role

Synthesizes the clock tree, then runs the post-CTS repair pass. Everything
timed before this stage used an ideal clock; the skew and hold numbers
here are the first trustworthy ones, which is why hold repair (and its
buffer cost) happens now.

## Operating notes

- The action surface splits into two levers — `actions.proposal_kind()`
  classifies each proposal. **Topology** (`CTS_CLUSTER_SIZE`/`DIAMETER`)
  changes the tree the repair pass will then see; **repair**
  (`SETUP_SLACK_MARGIN`/`TNS_END_PERCENT`) changes how hard that pass
  fixes. Mixed proposals are legal but hard to attribute.
- A hold-buffer explosion (`CTS_HOLD_BUFFER_BLOAT`) means repair is
  fighting the tree: reshape the tree (topology) before over-fixing
  harder (repair) — the buffers cost area and power on every downstream
  stage.
- When skew exceeds |WNS| (`CTS_SKEW_DOMINANT`), tree balance bounds this
  branch's timing; logic-side knobs won't move it.
- The repair knobs recur at floorplan and routing with independent
  values; staged execution (one `make` per stage) is what makes the
  per-stage values independent.

## Diagnostics emitted

`CTS_NO_TIMING` (blocker) · `CTS_FLOW_ERRORS` (warn) ·
`CTS_HOLD_BUFFER_BLOAT` (warn) · `CTS_SKEW_DOMINANT` (info)
