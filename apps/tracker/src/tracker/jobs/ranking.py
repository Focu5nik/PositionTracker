from dataclasses import dataclass
from enum import StrEnum

from ..providers.contract import SearchResult


class PositionOutcome(StrEnum):
    FOUND = "FOUND"
    NOT_FOUND = "NOT_FOUND"
    NO_DATA = "NO_DATA"
    AMBIGUOUS = "AMBIGUOUS"


@dataclass(frozen=True)
class DetectedPosition:
    outcome: PositionOutcome
    rank: int | None = None


def detect_position(
    result: SearchResult, target_place_id: str, top_n: int
) -> DetectedPosition:
    positions = [
        item.position
        for item in result.items
        if item.external_place_id == target_place_id and 1 <= item.position <= top_n
    ]
    if len(positions) > 1:
        return DetectedPosition(PositionOutcome.AMBIGUOUS)
    if positions:
        return DetectedPosition(PositionOutcome.FOUND, positions[0])
    if result.items and result.complete_to_rank >= top_n:
        return DetectedPosition(PositionOutcome.NOT_FOUND)
    return DetectedPosition(PositionOutcome.NO_DATA)
