# third_party/

## OpenROAD-flow-scripts (git submodule)

`OpenROAD-flow-scripts/` is a **pinned git submodule** — the complete EDA
backend: the RTL-to-GDS flow, the benchmark designs (`flow/designs/`:
gcd, aes, ibex, jpeg, ...), and the PDK platforms (`flow/platforms/`:
sky130hd, asap7, ...). No separate design or PDK download is needed.

Pinned versions (also in [`../versions.lock`](../versions.lock)):

| Component | Version |
|---|---|
| OpenROAD-flow-scripts | `e35c9b1f3717fd81ad604d1f8673360b8254edc4` |
| OpenROAD | `v2.0-21737` (built from the ORFS commit above) |

The pin is what the paper's numbers were produced with; nearby ORFS
versions run fine but shift baseline QoR.

The submodule reference (commit pin above + [`../.gitmodules`](../.gitmodules))
is part of the repository; a clone fetches it with:

```bash
git clone --recurse-submodules https://github.com/shuoren-mike/AgenticPD.git
# or, in an existing clone:
git submodule update --init --recursive third_party/OpenROAD-flow-scripts
```

Build it per the
[ORFS documentation](https://openroad-flow-scripts.readthedocs.io/) or let
the [Docker image](../docker/README.md) compile it for you. AgenticPD
never modifies ORFS source: every tuned parameter enters as a `make`
environment variable, and each search-tree node runs under its own
`FLOW_VARIANT`.
