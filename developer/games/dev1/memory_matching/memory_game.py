import random
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

ROWS = 4
COLS = 5
TOTAL_CARDS = ROWS * COLS
CARD_VALUES: List[int] = [value for value in range(10) for _ in range(2)]


def generate_shuffled_deck(seed: Optional[int] = None) -> List[int]:
    deck = CARD_VALUES.copy()
    rng = random.Random(seed)
    rng.shuffle(deck)
    return deck


@dataclass
class MemoryGameState:
    values: List[int]
    states: List[str] = field(default_factory=lambda: ["hidden"] * TOTAL_CARDS)

    def __post_init__(self) -> None:
        if len(self.values) != TOTAL_CARDS:
            raise ValueError(f"Deck must contain {TOTAL_CARDS} cards")
        if len(self.states) != TOTAL_CARDS:
            self.states = ["hidden"] * TOTAL_CARDS

    def all_pairs_found(self) -> bool:
        return all(state == "removed" for state in self.states)

    def is_valid_choice(self, index: int) -> bool:
        return 0 <= index < TOTAL_CARDS and self.states[index] == "hidden"

    def reveal(self, index: int) -> int:
        if not (0 <= index < TOTAL_CARDS):
            raise IndexError("Card index out of range")
        if self.states[index] == "removed":
            raise ValueError("Card already removed")
        self.states[index] = "revealed"
        return self.values[index]

    def hide(self, index: int) -> None:
        if self.states[index] == "revealed":
            self.states[index] = "hidden"

    def remove_pair(self, first: int, second: int) -> None:
        self.states[first] = "removed"
        self.states[second] = "removed"

    def serialize_for_client(self) -> Dict[str, List[str]]:
        return {"states": self.states.copy()}

    def snapshot(self) -> Dict[str, List[int]]:
        visible: Dict[str, List[int]] = {
            "revealed": [],
            "removed": [],
        }
        for idx, state in enumerate(self.states):
            if state == "revealed":
                visible["revealed"].append(idx)
            elif state == "removed":
                visible["removed"].append(idx)
        return visible


def card_coordinates(index: int) -> Tuple[int, int]:
    return divmod(index, COLS)


def linear_index(row: int, col: int) -> int:
    if not (0 <= row < ROWS and 0 <= col < COLS):
        raise IndexError("Row or column out of bounds")
    return row * COLS + col


def format_board(values: Sequence[int], states: Sequence[str], reveal_all: bool = False) -> str:
    """Return a string rendering of the board."""
    header = "    " + "  ".join(f"C{c+1:02d}" for c in range(COLS))
    lines = [header]
    for r in range(ROWS):
        parts = []
        for c in range(COLS):
            idx = r * COLS + c
            state = states[idx]
            if reveal_all or state == "revealed":
                cell = f"{values[idx]:>2}"
            elif state == "removed":
                cell = "  "
            else:
                cell = f" {chr(ord('a') + idx)}"
            parts.append(cell)
        lines.append(f"R{r+1:02d} " + "  ".join(parts))
    return "\n".join(lines)


def show_board_with_timer(values: Sequence[int], seconds: float) -> None:
    print("Board preview:")
    print(format_board(values, ["revealed"] * TOTAL_CARDS, reveal_all=True))
    time.sleep(seconds)
