"""Search-space loader for AgenticPD.

Reads spaces/sky130hd.yaml and exposes, per stage, the tunable
parameter set plus a helper to compose ORFS `make` env-var arguments from a
proposed {param_name: value} dict.

Mechanisms (see the yaml header for the full spec):
  env            -> ORFS make env var  KEY=value  (`orfs_var` overrides KEY,
                     used e.g. for the routing-stage GRT_* repair knobs that
                     remap onto the same SETUP_SLACK_MARGIN/TNS_END_PERCENT/
                     HOLD_SLACK_MARGIN/CAP_MARGIN vars floorplan/cts use --
                     safe because staged execution means only the stage
                     that's actually being (re)built consumes them)
  args:<VAR>     -> composed into VAR's arg string; re-adds compose_defaults
                     for VAR so earlier flags in that string aren't lost
  tcl:fastroute  -> DEFERRED (not yet supported; env + args: knobs only).
                     Params with this mechanism are excluded from stage_params() and
                     compose_env() raises if one is passed in anyway.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

SEARCH_SPACE_PATH = Path(__file__).resolve().parent / "spaces" / "sky130hd.yaml"

STAGE_NAMES = ("floorplan", "placement", "cts", "routing")

_CONFIG_MK_EXPORT_RE = re.compile(r"^export\s+([A-Za-z_][A-Za-z0-9_]*)\s*[:?]?=\s*(.+?)\s*(?:#.*)?$")


def read_design_overrides(design_config_path: Path) -> dict[str, str]:
    """Parse `export KEY = value` lines from a design's config.mk.

    The search-space yaml has one generic default per param (e.g.
    CORE_UTILIZATION: 40), but stock designs override several of these in
    their own config.mk (aes: CORE_UTILIZATION=20, jpeg: 50, ibex: 45 +
    PLACE_DENSITY_LB_ADDON=0.2, ...). The proposal schema is rebuilt per
    design from these values so each stage agent sees the design's real
    baseline instead of a design-agnostic default."""
    overrides: dict[str, str] = {}
    for line in design_config_path.read_text().splitlines():
        m = _CONFIG_MK_EXPORT_RE.match(line.strip())
        if m:
            overrides[m.group(1)] = m.group(2).strip()
    return overrides


@dataclass(frozen=True)
class ParamSpec:
    name: str
    stage: str
    type: str
    default: Any
    mechanism: str
    tier: Any
    min: Any = None
    max: Any = None
    values: list | None = None
    orfs_var: str | None = None
    flag: str | None = None
    applies_at: str | None = None
    note: str | None = None

    @property
    def is_env(self) -> bool:
        return self.mechanism == "env"

    @property
    def is_args(self) -> bool:
        return self.mechanism.startswith("args:")

    @property
    def is_tcl(self) -> bool:
        return self.mechanism.startswith("tcl:")

    @property
    def args_var(self) -> str | None:
        return self.mechanism.split(":", 1)[1] if self.is_args else None

    @property
    def env_key(self) -> str:
        """ORFS make env var this param writes (env mechanism only)."""
        return self.orfs_var or self.name


class SearchSpace:
    def __init__(self, path: Path = SEARCH_SPACE_PATH):
        self.path = path
        raw = yaml.safe_load(path.read_text())
        self.platform: str = raw["platform"]
        self.compose_defaults: dict[str, str] = raw.get("compose_defaults", {})
        self.disabled: dict[str, Any] = raw.get("disabled", {})
        self.params: dict[str, ParamSpec] = {}
        for stage in STAGE_NAMES:
            for name, spec in raw.get(stage, {}).items():
                self.params[f"{stage}.{name}"] = ParamSpec(
                    name=name,
                    stage=stage,
                    type=spec["type"],
                    default=spec.get("default"),
                    mechanism=spec["mechanism"],
                    tier=spec.get("tier"),
                    min=spec.get("min"),
                    max=spec.get("max"),
                    values=spec.get("values"),
                    orfs_var=spec.get("orfs_var"),
                    flag=spec.get("flag"),
                    applies_at=spec.get("applies_at"),
                    note=spec.get("note"),
                )

    def stage_params(self, stage: str, tiers: tuple = (1,)) -> list[ParamSpec]:
        """Tunable params for one stage, restricted to the given tier(s).
        tcl:* mechanisms are always excluded (deferred, see module docstring),
        regardless of tier."""
        return [
            p for p in self.params.values()
            if p.stage == stage and p.tier in tiers and not p.is_tcl
        ]

    def defaults(self, stage: str, tiers: tuple = (1,)) -> dict[str, Any]:
        return {p.name: p.default for p in self.stage_params(stage, tiers)}

    def compose_env(self, stage: str, values: dict[str, Any]) -> dict[str, str]:
        """Turn a {param_name: value} proposal for one stage into the ORFS
        make env-var dict (KEY=value strings), composing args:VAR strings.
        `values` keys are bare param names (e.g. "CORE_UTILIZATION"), looked
        up across all non-tcl tiers for that stage."""
        by_name = {
            p.name: p
            for p in self.stage_params(stage, tiers=(1, 2, "ablation", "fixed"))
        }
        env: dict[str, str] = {}
        args_parts: dict[str, list[str]] = {}

        for name, value in values.items():
            spec = by_name.get(name)
            if spec is None:
                raise KeyError(f"Unknown param '{name}' for stage '{stage}'")
            if spec.is_env:
                env[spec.env_key] = self._format(value)
            elif spec.is_args:
                var = spec.args_var
                args_parts.setdefault(var, [self.compose_defaults.get(var, "")])
                args_parts[var].append(f"{spec.flag} {self._format(value)}")
            elif spec.is_tcl:
                raise NotImplementedError(
                    f"'{name}' uses mechanism {spec.mechanism} -- not supported "
                    "yet (env + args: knobs only)."
                )

        for var, parts in args_parts.items():
            env[var] = " ".join(part for part in parts if part).strip()

        return env

    @staticmethod
    def _format(value: Any) -> str:
        if isinstance(value, bool):
            return "1" if value else "0"
        return str(value)
