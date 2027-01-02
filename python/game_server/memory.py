"""What the agent ordered and last saw, so that a briefing can say what became of it.

The game tells a player that a unit or a city needs an order. A person remembers
what it was doing. The agent gets that from here. It is never used to decide anything.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional


@dataclass(frozen=True)
class Order:
    x: int
    y: int
    build_type: Optional[int] = None  # None: the order was to move to (x, y)
    name: str = ""
    explore: bool = False  # the order was to explore by itself. The position says nothing then


class Memory:
    def __init__(self) -> None:
        self._game: Optional[int] = None
        self._turn = -1
        self._clear()

    def _clear(self) -> None:
        self.units: dict[int, Order] = {}
        self.production: dict[int, str] = {}  # by city
        self.research: Optional[str] = None

    def start_turn(self, game: Optional[int], turn: int) -> None:
        """Forget everything when another game or an older save was loaded."""
        if game != self._game or turn < self._turn:
            self._clear()
        self._game, self._turn = game, turn

    def moved(self, unit_id: int, x: int, y: int) -> None:
        self.units[unit_id] = Order(x, y)

    def exploring(self, unit_id: int) -> None:
        self.units[unit_id] = Order(-1, -1, explore=True)

    def building(self, unit_id: int, x: Optional[int], y: Optional[int], build_type: int, name: str) -> None:
        if x is None or y is None:
            self.units.pop(unit_id, None)
            return
        self.units[unit_id] = Order(x, y, build_type, name.removeprefix("BUILD_").replace("_", " ").lower())

    def look(self, cities: dict[str, Any], techs: dict[str, Any]) -> None:
        """Keep what the agent is shown now as in progress. What is finished stays until something follows it."""
        for c in cities["cities"]:
            if c.get("production"):
                self.production[c["id"]] = c["production"]["name"]
        if now := techs.get("current_research"):
            self.research = now["name"]
