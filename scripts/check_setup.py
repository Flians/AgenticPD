"""Environment doctor: verify the AgenticPD setup end to end.

Checks (in dependency order):
  1. Python dependencies importable (deepagents, langchain-openai, pydantic,
     yaml).
  2. ORFS submodule present (third_party/OpenROAD-flow-scripts/flow).
  3. ORFS tools built (yosys + openroad binaries under tools/install/, or on
     PATH).
  4. The packaged search space parses.
  5. Default agent prompts load.
  6. An LLM API key is exported (DASHSCOPE_API_KEY or DEEPSEEK_API_KEY).

Exit code 0 = ready to run scripts/run_tree.py. Each failed check prints a
hint. No LLM calls and no ORFS runs are made.
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

OK, BAD = "✓", "✗"
failures = 0


def check(name: str, ok: bool, hint: str = "") -> None:
    global failures
    print(f"  [{OK if ok else BAD}] {name}")
    if not ok:
        failures += 1
        if hint:
            print(f"      -> {hint}")


print("AgenticPD setup check\n")

# 1. python deps
for mod, pipname in (("deepagents", "deepagents"),
                     ("langchain_openai", "langchain-openai"),
                     ("pydantic", "pydantic"),
                     ("yaml", "pyyaml")):
    try:
        __import__(mod)
        check(f"python dep: {pipname}", True)
    except ImportError:
        check(f"python dep: {pipname}", False, f"pip install {pipname}")

# 2. ORFS submodule
flow = ROOT / "third_party" / "OpenROAD-flow-scripts" / "flow"
check("ORFS submodule checked out", (flow / "Makefile").exists(),
      "git submodule update --init --recursive third_party/OpenROAD-flow-scripts")
check("ORFS nested tool sources (tools/OpenROAD, tools/yosys)",
      (flow.parent / "tools" / "OpenROAD" / "CMakeLists.txt").exists()
      and (flow.parent / "tools" / "yosys" / "Makefile").exists(),
      "git submodule update --init --recursive third_party/OpenROAD-flow-scripts")

# 3. ORFS tools built
tools = flow.parent / "tools" / "install"
yosys = (tools / "yosys" / "bin" / "yosys").exists() or shutil.which("yosys")
openroad = ((tools / "OpenROAD" / "bin" / "openroad").exists()
            or shutil.which("openroad"))
check("yosys binary", bool(yosys), "build ORFS (see its documentation)")
check("openroad binary", bool(openroad), "build ORFS (see its documentation)")

# 4. search space
try:
    from agenticpd.search.search_space import SearchSpace
    space = SearchSpace()
    n = sum(len(space.stage_params(s, tiers=(1,)))
            for s in ("floorplan", "placement", "cts", "routing"))
    check(f"default search space parses ({n} tier-1 params)", n > 0)
except Exception as e:  # noqa: BLE001 - report anything to the user
    check("default search space parses", False, str(e))

# 5. prompts
try:
    from agenticpd.agents.prompts import load_judge_prompt, load_stage_prompts
    prompts = load_stage_prompts()
    _ = load_judge_prompt()
    check(f"default prompts load ({len(prompts)} stage + judge)",
          len(prompts) == 4)
except Exception as e:  # noqa: BLE001
    check("default prompts load", False, str(e))

# 6. API key
has_key = bool(os.environ.get("DASHSCOPE_API_KEY")
               or os.environ.get("DEEPSEEK_API_KEY"))
check("LLM API key exported", has_key,
      "export DASHSCOPE_API_KEY=... (or DEEPSEEK_API_KEY)")

print(f"\n{'ready: all checks passed' if failures == 0 else f'{failures} check(s) failed'}")
sys.exit(1 if failures else 0)
