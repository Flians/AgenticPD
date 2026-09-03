# Docker: a reproducible, agent-ready physical-design environment

This directory packages the paper's entire experimental environment as one
container image: the pinned EDA backend (OpenROAD-flow-scripts at
`e35c9b1f3`, OpenROAD `v2.0-21737` — see [`versions.lock`](../versions.lock)),
the benchmark designs and PDKs that ship inside ORFS, and the AgenticPD
agent harness installed on top. Building the image compiles the backend
from the pinned submodule, so the binaries in the container are built from
the same pinned source the paper used.

- [`../Dockerfile`](../Dockerfile) — the image definition (build context is
  the repository root)
- [`docker-compose.yml`](docker-compose.yml) — ready-made services for
  reproduction and development
- [`.env.example`](.env.example) — API keys and resource caps

## Quick start

```bash
git clone --recurse-submodules https://github.com/shuoren-mike/AgenticPD.git
cd AgenticPD/docker
cp .env.example .env            # fill in DASHSCOPE_API_KEY
docker compose build            # ~1 h: compiles OpenROAD + yosys from the pin
docker compose run --rm agenticpd                  # environment doctor
```

Run a search session (gcd is a small sanity design; the paper's benchmarks
run the same way — see the top-level README, "Run a session"):

```bash
docker compose run --rm agenticpd \
    python3 scripts/run_tree.py gcd ./designs/sky130hd/gcd/config.mk \
        gcd_sky130hd_tree_s1
```

Session outputs persist on the host under `../workspace/sessions/<name>/`
(the compose file bind-mounts `workspace/`), so results survive the
container.

Plain Docker, without compose:

```bash
docker build -t agenticpd ..            # from this directory
docker run -e DASHSCOPE_API_KEY -v "$PWD/../workspace:/AgenticPD/workspace" \
    -it agenticpd bash
```

## Services

| Service | What it is for |
|---|---|
| `agenticpd` | Reproduction: the image exactly as built. Default command is the environment doctor (`scripts/check_setup.py`); pass any other command to `docker compose run`. |
| `dev` | Development: same image with `src/`, `scripts/`, and `tests/` bind-mounted from the host. The package is installed editable, so host edits to agents, prompts, or search spaces apply immediately — no rebuild of the 1 h backend layer. |

```bash
docker compose run --rm dev             # interactive shell, live-editable code
```

## Resource control

Two independent knobs (both settable in `.env`):

- `AGENTICPD_NUM_CORES` (default 8) — `openroad -threads` per backend run.
  ORFS would otherwise claim every core; keep this modest when running
  parallel sessions.
- `AGENTICPD_CPUS` (default 16) — hard CPU cap for the container as a whole
  (compose `cpus:`).

Building the image needs ≥8 GB RAM; a running session peaks at a few GB per
concurrent backend stage.

## Why "agent-ready"

The container is more than a frozen toolchain — it is the paper's
agent-ready physical-design environment, and its interfaces are usable from
any agent framework, not just the bundled deepagents harness:

- **Stage skills.** Each stage ships as a self-contained skill package
  (`src/agenticpd/agents/skills/{floorplan,placement,cts,routing}/`): a
  skill card (`SKILL.md`), a typed action surface (`actions.py`), and a
  structured observation surface with rule-based diagnostics
  (`observe.py`). Any agent framework can drive them — see
  README § Stage skills.
- **Stage-scoped actions.** The flow is exposed stage by stage
  (`ORFSRunner.run_stage`): one `make` invocation per stage, carrying only
  that stage's parameters, instead of an opaque full-flow run. Agents act
  where they reason.
- **Typed action schemas.** Each stage's tunable knobs come from a YAML
  search space (`SearchSpace.stage_params`) with types, bounds, and an
  injection `mechanism` (env / args / tcl). Proposals are validated before
  anything executes — the LLM never touches `make` or the shell.
- **Structured execution feedback.** Every stage run returns parsed
  metadata (per-stage WNS/TNS via `stage_wns` / `stage_tns`, failure
  classification with log excerpts) rather than raw EDA logs, and each tree
  node persists a machine-readable `node.json`.
- **Stage-aware state reuse.** `CheckpointManager` inherits all
  pre-branch-stage results into a new `FLOW_VARIANT` and verifies (mtime
  guard) that inherited stages are never silently rebuilt — branching from
  an intermediate design state is a first-class, cheap action.
- **Deterministic substrate.** For a fixed configuration and thread count
  the backend reproduces the same QoR, so an agent's observations are
  attributable to its actions, and run-to-run variation comes from the
  agent's own stochasticity.

In short: `docker compose build` gives you a self-contained environment in
which an LLM agent can observe, act, branch, and be evaluated on a real
RTL-to-GDS flow — with the exact backend state the paper used.
