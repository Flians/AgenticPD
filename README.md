# AgenticPD

A multi-agent LLM tree search that tunes **OpenROAD-flow-scripts (ORFS)**
physical-design parameters to maximize post-route **WNS** (worst negative
slack, setup); global-route WNS guides the search, post-route signoff
confirms the result. Built natively on the
[deepagents](https://pypi.org/project/deepagents/) framework.

## Architecture

```
                 ┌───────────────────────────────┐
                 │          Judge Agent          │  reads the search tree,
                 │  (deepagents deep agent)      │  picks (parent, stage) to
                 └──────┬─────────────┬──────────┘  branch, delegates stages
                        │ task        │ tools
        ┌───────────────┴──────┐   submit_branch_decision
        │   4 Stage Agents     │   run_stage_and_observe
        │ floorplan placement  │
        │ cts       routing    │      Python harness (deterministic):
        │ each owns ONE typed  │      compose env → staged `make` →
        │ `propose_params` tool│      parse metadata → WNS back to Judge
        └──────────────────────┘
```

- **Tree search, not a linear loop.** Each node is one flow through the
  4-stage pipeline (floorplan → placement → cts → routing; synthesis runs
  inside the floorplan stage) under its own ORFS `FLOW_VARIANT`. The Judge branches from any prior node at any stage.
  The routing stage's branch point is global route; detailed routing and
  signoff are appended only for the reported incumbent (see below).
- **Observation Tool.** Before every branch decision the harness computes an
  adaptive profile from the tree — per-node revisit counts and per-stage
  bottleneck gaps — and hands it to the Judge together with the compressed
  tree snapshot; each stage agent's one-sentence conclusion is recorded with
  its node as cross-iteration experience.
- **Stage context.** The retrieved knowledge block is placed in each stage
  agent's system prompt by the harness; the upstream stage results, the
  recorded experience and the Judge's stage-specific hint are dispatched to
  the activated stage agent through the Judge's delegation message, with the
  harness enforcing the pipeline order and refusing out-of-order calls.
- **Bef(s) checkpoint reuse.** A child branching at stage *s* inherits every
  stage-file before *s* (plus the `objects/` tree and loose results) from its
  ancestors by `copy2`, so ORFS's make dependency chain only runs from *s*
  onward. An mtime guard verifies inherited files are never silently rebuilt.
- **The LLM never touches `make`.** Stage agents emit typed,
  bounds-validated parameter proposals through a structured tool; Python owns
  all execution, enforces protocol order, and refuses out-of-order calls.
- **GR-proxy search, post-DR reporting (default)** (the paper's protocol, and the
  default): during the search every candidate is ranked by its WNS right
  after global route — detailed routing, the dominant time sink, is applied
  ONCE to the final incumbent, whose post-DR signoff WNS (ORFS `6_report`,
  OpenRCX extraction) is what gets reported. `--dr-every-node` switches to a
  stricter (far slower) mode that detail-routes every node and searches on
  the post-DR value directly.

## Repository layout

```
src/agenticpd/
├── agents/                  # deepagents adaptation layer
│   ├── deep_tree.py         #   Judge orchestration: one trajectory per node
│   ├── stage_agent.py       #   typed propose_params tool + proposal parsing
│   ├── skills/              #   per-stage capability packages (code + card):
│   │   ├── base.py          #     typed validation, observations, diagnostics
│   │   └── floorplan/ placement/ cts/ routing/
│   │       ├── SKILL.md     #     skill card: role, knobs, failure modes
│   │       ├── actions.py   #     typed action surface (+ risk helpers)
│   │       └── observe.py   #     metrics + rule-based diagnostics
│   └── prompts/             #   DEFAULT prompts (markdown, user-overridable)
│       ├── judge.md
│       ├── floorplan.md  placement.md  cts.md  routing.md
├── knowledge/               # GraphRAG layer (optional at runtime)
│   ├── graph.yaml           #   documentation-grounded knowledge graph
│   ├── graph.py             #   per-stage retrieval into agent context
│   └── embed.py             #   lexical (default) / bge dense embedders
├── flow/                    # ORFS backend execution
│   ├── orfs.py              #   staged runner: one `make` call per stage
│   ├── checkpoint.py        #   Bef(s) inheritance + mtime guard
│   └── watchdog.py          #   agentic DRT watchdog
├── search/                  # search-space + tree data model
│   ├── tree.py              #   node/tree bookkeeping
│   ├── search_space.py      #   YAML space → typed schema + env composition
│   └── spaces/              #   sky130hd.yaml, asap7.yaml
└── model.py                 # LLM endpoint builders (env-var API keys)
tests/                       # LLM-free smoke tests (pytest tests/)
docker/
├── README.md                # the containerized agent-ready environment
├── docker-compose.yml       # reproduction + live-editable dev services
└── .env.example             # API keys and resource caps
Dockerfile                   # ORFS + AgenticPD in one image
versions.lock                # pinned backend versions
scripts/
├── run_tree.py              # entry point: one tree-search session
├── run_baseline.py          # node-0 style ORFS-default baseline (no LLM)
├── check_setup.py           # environment doctor: deps, ORFS, keys
├── summarize_sessions.py    # one-line-per-session results table
└── export_tree.py           # render a session's search tree (ASCII / DOT)
third_party/                 # see third_party/README.md
└── OpenROAD-flow-scripts/   # git submodule (pinned) — brings the designs
                             #   (flow/designs/) and the PDK platforms
                             #   (flow/platforms/: sky130hd, asap7, ...) with it
```

## Setup

### 1. ORFS (git submodule)

```bash
git clone --recurse-submodules https://github.com/shuoren-mike/AgenticPD.git
# or, in an existing clone (recursive: ORFS nests its own tool submodules):
git submodule update --init --recursive third_party/OpenROAD-flow-scripts
```

The submodule is pinned to the commit our experiments used (OpenROAD
`v2.0-21737`); nearby versions likely work but will shift baseline numbers.
Build it per the
[ORFS documentation](https://openroad-flow-scripts.readthedocs.io/), then
verify the flow works (gcd is tiny, ~1–2 min):

```bash
cd third_party/OpenROAD-flow-scripts/flow
make DESIGN_CONFIG=./designs/sky130hd/gcd/config.mk
```

AgenticPD never modifies ORFS source — every parameter is passed as a `make`
environment variable, and each tree node runs under its own `FLOW_VARIANT`.

Note that the benchmark designs (gcd, aes, ibex, jpeg, ...) and the PDK
platforms (sky130hd, asap7, nangate45, ...) all ship inside ORFS itself
(`flow/designs/`, `flow/platforms/`), so this one submodule is the complete
backend — no separate PDK download is required.

Alternatively, build everything in Docker (compiles OpenROAD from the
pinned submodule; ~1 h) — see [`docker/`](docker/) for the compose setup,
a live-editable dev service, and resource-cap configuration:

```bash
cd docker && cp .env.example .env   # fill in DASHSCOPE_API_KEY
docker compose build
docker compose run --rm agenticpd   # environment doctor
```

### 2. Python package

```bash
pip install -e .
python3 tests/test_smoke.py    # LLM-free sanity check (also: pytest tests/)
```

Note: `scripts/` are run from the repo clone (no console entry points are
installed).

### 3. API key

Sessions drive an OpenAI-compatible chat endpoint. The default entry point
uses DashScope (`deepseek-v3.2` / `qwen3.5` / `kimi-k2.5`; `qwen3.5` maps
to the served `qwen3.5-flash` variant, and `kimi-k2.5` runs with its
thinking mode disabled — see `model.py`):

```bash
export DASHSCOPE_API_KEY=sk-...
```

(`model.py` also ships a DeepSeek-official builder via `DEEPSEEK_API_KEY`;
any OpenAI-compatible endpoint is a few lines to add.)

## Run a session

```bash
python3 scripts/run_tree.py gcd ./designs/sky130hd/gcd/config.mk \
    gcd_sky130hd_tree_s1 --backbone deepseek-v3.2 --platform sky130hd
```

Arguments: `<design> <design_config> <session_name>`. Useful flags:

- `--iters N` — total tree nodes including the initial ORFS-default baseline
  node (default 20 = 1 baseline + 19 search iterations)

- `--platform sky130hd|asap7` — picks the matching packaged search space
  (`search/spaces/<platform>.yaml`; errors if none exists)
- `--orfs-root <flow_dir>` / `--search-space <yaml>` for custom setups
- `--prompts-dir <dir>` / `--knowledge-file <txt>` — your own prompts
- `--knowledge-graph <yaml>` / `--kg-embedder <name>` /
  `--no-knowledge-graph` — GraphRAG retrieval (see "Knowledge graph" below;
  on by default with the dependency-free lexical retriever)
- `--no-design-anchor` — proposal schema with the plain yaml ranges only
  (see "Search spaces" below)
- `--resume` — continue a session from its existing `node_*/node.json`
- `--dr-every-node` — stricter mode: detailed-route every node and search on
  post-DR WNS (default = GR-proxy search + one final DR, see above)
- `--heuristic-judge` — the paper's Judge ablation: a deterministic
  max-bottleneck Judge in place of the LLM Judge; stage agents, prompts,
  search space and protocol unchanged
- `--branch-fatigue` — opt-in Judge diversification guidance, not used for
  any paper result

Library component, not enabled by the default entry point — **agentic DRT
watchdog** (`flow/watchdog.py`, built by `make_route_watchdog` when
`AGENTICPD_ROUTE_WATCHDOG=1` and passed to `ORFSRunner.run_stage`): when a
detailed route runs abnormally long, an agent reads the live DRC-violation
trajectory and decides to keep routing or abort the configuration, instead
of a fixed wall-clock timeout killing runs that are still converging. Mostly
useful with `--dr-every-node`, where every node pays the DR cost.

The benchmark designs and PDKs ship inside the ORFS submodule; the paper's
six benchmark/PDK pairs are run the same way, e.g.

```bash
python3 scripts/run_tree.py aes  ./designs/sky130hd/aes/config.mk aes_sky130hd_tree_s1 --platform sky130hd
python3 scripts/run_tree.py jpeg ./designs/asap7/jpeg/config.mk   jpeg_asap7_tree_s1   --platform asap7
```

(likewise `ibex`, on either PDK). Outputs land in
`workspace/sessions/<session_name>/`:

- `node_XXX/node.json` — branch decision, parameters, per-stage WNS, the
  stage agents' conclusions
- `session_summary.json` — best node / best WNS / failure count

Companion tools:

```bash
python3 scripts/check_setup.py              # verify deps/ORFS/keys first
python3 scripts/run_baseline.py gcd ./designs/sky130hd/gcd/config.mk
python3 scripts/summarize_sessions.py       # results table across sessions
python3 scripts/export_tree.py <session> --dot tree.dot   # search-tree viz
```

Concurrency notes: set `AGENTICPD_NUM_CORES` to cap `openroad -threads` per
run (the runner passes 8 when unset; ORFS itself would use every core), and
give each run its own session name —
`FLOW_VARIANT`s are derived from it, so parallel sessions never clobber.
Wall-clock caps: `AGENTICPD_STAGE_TIMEOUT_S` (default 7200 s) bounds every
stage run and turns an overrun into a failed node; the single final
detailed route of a session uses `AGENTICPD_FINAL_DR_TIMEOUT_S` (default
21600 s) instead.

## Configuring the agents (prompts & knowledge)

The packaged prompts (`src/agenticpd/agents/prompts/*.md`) are deliberately
**generic** physical-design guidance — they run out of the box on any
design/PDK, and they are what you get by default.

**If you just want it to run: use the defaults. If you want the best
results: tune the prompts for your design.** The agents' quality tracks the
quality of the domain guidance you give them. Two override hooks:

1. `--prompts-dir <dir>` — a directory with any of `floorplan.md`,
   `placement.md`, `cts.md`, `routing.md`, `judge.md`. Files you provide
   replace the defaults; missing ones fall back. Start by copying the
   packaged directory and editing.
2. `--knowledge-file <txt>` — free-text design/PDK knowledge (e.g. "this
   design is macro-dominated; utilization above X has always congested")
   appended to every stage agent's context.

Things worth encoding once you know your design: which knobs actually move
WNS on your PDK, sensible directional ranges, and known failure regions.
Expect a few iterations of prompt tuning to outperform the generic defaults
significantly.

## Stage skills

`src/agenticpd/agents/skills/` packages each stage's capabilities as one
self-contained skill — code, not just prompt text:

- **`SKILL.md`** — the skill card: the stage's role in the flow, its
  knobs, operating notes, and the diagnostics it can emit;
- **`actions.py`** — the typed action surface: parameter specs, defaults,
  bounds/enum validation, ORFS env composition, plus stage-specific
  helpers (e.g. `floorplan.actions.proposal_risk()`,
  `cts.actions.proposal_kind()`);
- **`observe.py`** — the structured observation surface: stage metrics
  extracted from ORFS metadata plus rule-based diagnostics with stable
  codes (`FP_UTIL_HIGH`, `CTS_HOLD_BUFFER_BLOAT`, `RT_DRC_STALLED`, ...).

The default entry point (`run_tree.py`) drives the flow through the typed
proposal schema and the per-stage WNS readings; the skill packages expose
the same search-space, env-composition and metadata surfaces as a library
for other harnesses and for offline analysis. Any agent harness can drive
them:

```python
from agenticpd.agents.skills import get_skill
from agenticpd.search.search_space import SearchSpace

skill = get_skill("floorplan")
space = SearchSpace()                        # packaged sky130hd space
ok, errs = skill.validate(space, {"CORE_UTILIZATION": 45})
env = skill.compose_env(space, ok)           # -> ORFS make env vars
obs = skill.observe(metadata)                # -> metrics + diagnostics
```

`tests/test_skills.py` keeps the skill layer in sync with the packaged
search spaces and the ORFS metadata key shapes.

## Knowledge graph (GraphRAG)

`src/agenticpd/knowledge/` adds a retrieval layer on top of the prompts: a
**documentation-grounded knowledge graph** (`graph.yaml`) whose edges are
causal relations between stage-level actions and their downstream metric
effects, distilled from the ORFS variable documentation. At every activated
stage, the edges most similar to the current stage condition are retrieved
and injected into that stage agent's context as a knowledge block —
alongside the upstream QoR, cross-iteration experience, and the Judge's
hint.

**GraphRAG is never a hard dependency.** Three modes:

- **Default**: the packaged graph with the built-in *lexical* retriever —
  pure Python, deterministic, no extra dependencies, no model download.
- **Dense retrieval** (optional): `pip install .[rag]`, then
  `--kg-embedder BAAI/bge-large-en-v1.5` to embed edges with the base
  [bge-large-en-v1.5](https://huggingface.co/BAAI/bge-large-en-v1.5) model
  (or any sentence-transformers model). We use the original base model
  as-is — no fine-tuning code or tuned weights are part of this artifact.
- **Off**: `--no-knowledge-graph` runs with prompts only.

Pass your own graph with `--knowledge-graph <yaml>` (same edge schema as
the packaged one). `tests/test_knowledge.py` checks that every Tier-1 knob
in the packaged search spaces is covered by at least one edge.

## Search spaces

`search/spaces/<platform>.yaml` (sky130hd, asap7) is selected automatically
from `--platform`; the default live space is 13 tunable env/args knobs
across the 4 stages (plus one deferred tcl-mechanism knob and documented
tier-2 extensions). Each parameter carries a `mechanism` (`env`, `args:VAR`,
or `tcl:fastroute`) telling the runner how to inject it, plus type/bounds
used to build the stage agents' typed proposal schema. Repair knobs
(`SETUP_SLACK_MARGIN`, `TNS_END_PERCENT`, ...) act at floorplan, cts *and*
routing; ORFS env vars are global per `make` call, so per-stage independent
values are exactly why execution is staged (one `make` per stage carrying
only that stage's parameters). Pass your own YAML with `--search-space`.

The yaml range is the action space. The stage agents' typed proposal schema
is additionally *anchored to the design*: every field description shows the
design's own `config.mk` value where it overrides the generic default, and
for the geometry/density knobs (`CORE_UTILIZATION`, `CORE_ASPECT_RATIO`,
`CORE_MARGIN`, `PLACE_DENSITY_LB_ADDON`) the numeric bounds are intersected
with a ±50 % band around that value so agents calibrate to the design at
hand. `--no-design-anchor` drops the band and exposes the plain yaml ranges.

Timing-valued knobs (`SETUP_SLACK_MARGIN`, `GRT_SETUP_SLACK_MARGIN`, ...) are
passed to ORFS verbatim and read in the platform library's time unit (ns on
sky130hd, ps on ASAP7); the packaged ranges are used as they are.

## Citation

If you use AgenticPD in your research, please cite the ASP-DAC 2027 paper:

```bibtex
@inproceedings{ren2027agenticpd,
  title     = {{AgenticPD}: A Stage-Aware Agentic Framework for Closed-Loop
               Physical Design Optimization},
  author    = {Ren, Shuo and Cheng, Zijin and Han, Yaohui and Shen, Libo and
               Jin, Leilei and Tian, Wanting and Fu, Rongliang and Wang, Chao
               and Yu, Bei and Ho, Tsung-Yi},
  booktitle = {Asia and South Pacific Design Automation Conference (ASP-DAC)},
  year      = {2027}
}
```

## License

BSD 3-Clause — see [LICENSE](LICENSE).
