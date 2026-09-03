"""The floorplan stage skill (see SKILL.md for the card)."""
from pathlib import Path

from ..base import StageSkill
from . import actions, observe

SKILL = StageSkill(
    stage="floorplan",
    title="Floorplan",
    card_path=Path(__file__).parent / "SKILL.md",
    observe=observe.from_metadata,
)
