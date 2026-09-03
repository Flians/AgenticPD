"""ORFS stage-file checkpointing for the tree search (Bef(s) reuse).

Each tree node has its own FLOW_VARIANT (own results dir). When a child
branches from a parent at stage s, the result files of every stage BEFORE s
are copied (`copy2`, mtimes preserved) from their canonical source variants
into the child's results dir; ORFS's make dependency chain then sees those
stages as already built and runs only from s onward. This is the paper's
"a branch at stage s reuses the cached Bef(s) results instead of recomputing
them" mechanism.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import TYPE_CHECKING

from ..search.tree import STAGE_FILE_PATTERNS, STAGE_ORDER

if TYPE_CHECKING:
    from .orfs import ORFSRunner

# ORFS stage result files are prefixed "<digit>_"; everything else in a
# results dir (clock_period.txt, ...) is flow-shared state that make's
# dependency chain also checks, so a child variant must inherit it too.
_STAGE_PREFIX = re.compile(r"^\d_")


class CheckpointManager:
    def __init__(self, runner: "ORFSRunner") -> None:
        self._runner = runner

    def results_dir(self, flow_variant: str) -> Path:
        return (
            Path(self._runner.orfs_root)
            / "results" / self._runner.platform / self._runner.design / flow_variant
        )

    def objects_dir(self, flow_variant: str) -> Path:
        return (
            Path(self._runner.orfs_root)
            / "objects" / self._runner.platform / self._runner.design / flow_variant
        )

    @staticmethod
    def stages_before(branch_stage: str) -> list[str]:
        return STAGE_ORDER[: STAGE_ORDER.index(branch_stage)]

    def inherit_stages(
        self,
        *,
        stage_source_variant: dict[str, str],
        stages: list[str],
        to_variant: str,
    ) -> dict[str, int]:
        """Copy each stage's result files from its source variant into the
        child variant's results dir. Returns {stage: files_copied} so the
        caller can log/verify the inheritance actually happened.

        Also copies (a) the loose non-stage files of the results dir
        (clock_period.txt, ...) and (b) the whole per-variant objects/ dir
        (merged .lib, preprocessed libs) from the nearest source variant.
        Without (b), the first make call regenerates objects/lib/* with fresh
        mtimes, make then considers the copied 1_synth.v stale, and silently
        rebuilds the ENTIRE flow with only this call's env -- i.e. defaults
        upstream, so the node's recorded config would silently differ from
        what actually ran. Keep (a)+(b)."""
        dst = self.results_dir(to_variant)
        dst.mkdir(parents=True, exist_ok=True)
        copied: dict[str, int] = {}
        for stage in stages:
            src_variant = stage_source_variant.get(stage)
            if not src_variant:
                copied[stage] = 0
                continue
            src = self.results_dir(src_variant)
            n = 0
            if src.exists():
                for pattern in STAGE_FILE_PATTERNS.get(stage, []):
                    for f in src.glob(pattern):
                        if f.is_file():
                            shutil.copy2(f, dst / f.name)
                            n += 1
            copied[stage] = n
        nearest = next(
            (stage_source_variant.get(s) for s in reversed(stages)
             if stage_source_variant.get(s)),
            None,
        )
        if nearest:
            src = self.results_dir(nearest)
            n = 0
            if src.exists():
                for f in src.iterdir():
                    if f.is_file() and not _STAGE_PREFIX.match(f.name):
                        shutil.copy2(f, dst / f.name)
                        n += 1
            copied["_loose"] = n
            src_obj = self.objects_dir(nearest)
            n = 0
            if src_obj.exists():
                shutil.copytree(
                    src_obj, self.objects_dir(to_variant),
                    copy_function=shutil.copy2, dirs_exist_ok=True,
                )
                n = sum(1 for f in self.objects_dir(to_variant).rglob("*") if f.is_file())
            copied["_objects"] = n
        return copied

    def snapshot_mtimes(
        self, flow_variant: str, stages: list[str]
    ) -> dict[str, int]:
        """Record mtimes of the inherited stage files right after inherit;
        pass the result to verify_inherited_unchanged after each make call."""
        d = self.results_dir(flow_variant)
        snap: dict[str, int] = {}
        for stage in stages:
            for pattern in STAGE_FILE_PATTERNS.get(stage, []):
                for f in d.glob(pattern):
                    if f.is_file():
                        snap[f.name] = f.stat().st_mtime_ns
        return snap

    def verify_inherited_unchanged(
        self, flow_variant: str, snapshot: dict[str, int]
    ) -> list[str]:
        """Return the inherited files make rebuilt (or deleted) behind our
        back -- non-empty means the node's labeled config did NOT run and the
        node must be failed loudly, never recorded as data."""
        d = self.results_dir(flow_variant)
        changed: list[str] = []
        for name, mt in snapshot.items():
            p = d / name
            if not p.exists() or p.stat().st_mtime_ns != mt:
                changed.append(name)
        return changed
