"""Default agent prompts, one markdown file per agent.

These are deliberately GENERIC physical-design guidance so the framework runs
out of the box on any design. For best results on a specific design/PDK,
copy this directory, tune the prompts (and optionally add design knowledge
via the runner's --knowledge-file), and point --prompts-dir at your copy.
Files missing from a custom directory fall back to the packaged defaults.
"""
from pathlib import Path

_DEFAULT_DIR = Path(__file__).resolve().parent
STAGES = ("floorplan", "placement", "cts", "routing")


def _load(name: str, prompts_dir: Path | str | None) -> str:
    if prompts_dir:
        f = Path(prompts_dir) / f"{name}.md"
        if f.exists():
            return f.read_text()
    return (_DEFAULT_DIR / f"{name}.md").read_text()


def load_stage_prompts(prompts_dir: Path | str | None = None) -> dict[str, str]:
    return {s: _load(s, prompts_dir) for s in STAGES}


def load_judge_prompt(prompts_dir: Path | str | None = None) -> str:
    return _load("judge", prompts_dir)


STAGE_PROMPTS = load_stage_prompts()
