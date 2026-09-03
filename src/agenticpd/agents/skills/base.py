"""Shared machinery for stage skills.

A skill's two surfaces are built from the primitives here:

- the ACTION surface is a typed, validated parameter protocol over the
  YAML search space (``validate_proposal``): unknown knobs, type errors,
  and out-of-bounds values are rejected *before* anything executes;
- the OBSERVATION surface is a :class:`StageObservation` -- stage metrics
  extracted from ORFS ``metadata.json`` (keys follow the ORFS METRICS2.1
  naming, e.g. ``cts__timing__setup__ws``) plus rule-based
  :class:`Diagnostic` flags, in a shape an LLM context can consume
  directly (``to_context``).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from ...search.search_space import ParamSpec, SearchSpace

# Diagnostic severities, mildest first.
INFO = "info"
WARN = "warn"
BLOCKER = "blocker"


# ---------------------------------------------------------------- metadata --

def meta_float(metadata: dict[str, Any], key: str) -> float | None:
    """Read one ORFS metadata value as float; None if absent/non-numeric."""
    val = metadata.get(key)
    try:
        return float(val) if val is not None else None
    except (TypeError, ValueError):
        return None


def meta_int(metadata: dict[str, Any], key: str) -> int | None:
    val = meta_float(metadata, key)
    return int(val) if val is not None else None


def meta_series(metadata: dict[str, Any], key_prefix: str) -> list[float]:
    """Collect an ORFS per-iteration series (``<prefix>__iter:N`` keys),
    ordered by N. E.g. the detailed-route DRC-violation trajectory."""
    points: list[tuple[int, float]] = []
    marker = f"{key_prefix}__iter:"
    for key, val in metadata.items():
        if key.startswith(marker):
            try:
                points.append((int(key[len(marker):]), float(val)))
            except (TypeError, ValueError):
                continue
    return [v for _, v in sorted(points)]


# ------------------------------------------------------------ observations --

@dataclass(frozen=True)
class Diagnostic:
    """One rule-based finding about a stage run, at ``info``/``warn``/
    ``blocker`` severity. ``code`` is stable and machine-matchable;
    ``message`` is for the agent's context."""
    severity: str
    code: str
    message: str

    def render(self) -> str:
        return f"[{self.severity}] {self.code}: {self.message}"


@dataclass
class StageObservation:
    """Structured result of one stage run, as the agent sees it."""
    stage: str
    metrics: dict[str, Any]
    diagnostics: list[Diagnostic] = field(default_factory=list)

    def to_context(self) -> dict[str, Any]:
        """Compact dict for an LLM context: None-valued metrics dropped,
        diagnostics rendered."""
        return {
            "stage": self.stage,
            "metrics": {k: v for k, v in self.metrics.items() if v is not None},
            "diagnostics": [d.render() for d in self.diagnostics],
        }

    def blocking(self) -> bool:
        return any(d.severity == BLOCKER for d in self.diagnostics)


def delta(prev: StageObservation, cur: StageObservation,
          keys: tuple[str, ...] = ("setup_wns", "setup_tns")) -> dict[str, float]:
    """Metric deltas between two observations of the same stage (cur - prev);
    used by agents to attribute movement to their last proposal."""
    out: dict[str, float] = {}
    for k in keys:
        a, b = prev.metrics.get(k), cur.metrics.get(k)
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            out[k] = b - a
    return out


# ----------------------------------------------------------------- actions --

def validate_proposal(
    space: SearchSpace,
    stage: str,
    proposal: dict[str, Any],
    tiers: tuple = (1,),
) -> tuple[dict[str, Any], list[str]]:
    """Validate an agent's raw proposal against the search space.

    Returns ``(accepted, errors)``: ``accepted`` holds the type-coerced
    values that passed every check; ``errors`` holds one message per
    rejected entry (unknown knob for this stage, wrong type, out of
    bounds, or not a member of an enum). Nothing in ``accepted`` can make
    the staged runner execute an out-of-space configuration.
    """
    specs: dict[str, ParamSpec] = {p.name: p for p in space.stage_params(stage, tiers)}
    accepted: dict[str, Any] = {}
    errors: list[str] = []
    for name, value in proposal.items():
        p = specs.get(name)
        if p is None:
            errors.append(f"'{name}' is not a tunable {stage}-stage parameter")
            continue
        coerced = _coerce(p, value)
        if coerced is None:
            errors.append(f"'{name}'={value!r} is not a valid {p.type}")
            continue
        if p.type in ("int", "float"):
            if p.min is not None and coerced < p.min:
                errors.append(f"'{name}'={coerced} below min {p.min}")
                continue
            if p.max is not None and coerced > p.max:
                errors.append(f"'{name}'={coerced} above max {p.max}")
                continue
        if p.type == "enum" and coerced not in (p.values or []):
            errors.append(f"'{name}'={coerced!r} not in {p.values}")
            continue
        accepted[name] = coerced
    return accepted, errors


def _coerce(p: ParamSpec, value: Any):
    try:
        if p.type == "int":
            return int(value) if not isinstance(value, bool) else None
        if p.type == "float":
            return float(value) if not isinstance(value, bool) else None
        if p.type == "bool":
            if isinstance(value, bool):
                return value
            if isinstance(value, (int, float)) and value in (0, 1):
                return bool(value)
            if isinstance(value, str) and value.strip() in ("0", "1", "true", "false", "True", "False"):
                return value.strip() in ("1", "true", "True")
            return None
        if p.type == "enum":
            return value
    except (TypeError, ValueError):
        return None
    return None


# ------------------------------------------------------------------ skills --

@dataclass(frozen=True)
class StageSkill:
    """One stage's complete capability package.

    ``observe`` maps an ORFS metadata dict to a :class:`StageObservation`;
    the action surface is closed over the skill's stage name so every
    proposal is validated against exactly that stage's slice of the search
    space.
    """
    stage: str
    title: str
    card_path: Path
    observe: Callable[[dict[str, Any]], StageObservation]
    tiers: tuple = (1,)

    def card(self) -> str:
        """The SKILL.md card text (can be appended to a stage prompt)."""
        return self.card_path.read_text()

    def param_specs(self, space: SearchSpace) -> list[ParamSpec]:
        return space.stage_params(self.stage, self.tiers)

    def defaults(self, space: SearchSpace) -> dict[str, Any]:
        return space.defaults(self.stage, self.tiers)

    def validate(self, space: SearchSpace,
                 proposal: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
        return validate_proposal(space, self.stage, proposal, self.tiers)

    def compose_env(self, space: SearchSpace,
                    accepted: dict[str, Any]) -> dict[str, str]:
        """Accepted proposal -> ORFS make env for the staged runner. Call
        with the *accepted* dict from :meth:`validate` only."""
        return space.compose_env(self.stage, accepted)
