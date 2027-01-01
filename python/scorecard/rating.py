"""The play rating: how strong a civilization is next to its rivals, from 0 to 100.

For each stat the score is mine / (mine + the average rival's), times 100. So 50
is level with the average rival, 67 is twice as strong, and 33 is half as strong.
The rating is the weighted average of the stats below. Change the weights here.
"""

from __future__ import annotations

from typing import Any, Optional

WEIGHTS = {"population": 25, "production": 20, "science": 25, "land": 10, "gold": 10, "military": 10}

# Civ's Demographics screen inflates population: a city of size n counts as n ** 2.8 thousand people.
POPULATION_POWER = 2.8

Stats = dict[str, float]


def stats(player: dict[str, Any]) -> Stats:
    """The rated stats of one player in a demographics reply.

    Newer DLLs also send plain counts. Those are finer than the screen's figures, so they win.
    """
    raw = player["stats"]
    return {
        "population": player.get("citizens", max(0, raw["population"]) ** (1 / POPULATION_POWER)),
        "production": max(0, raw["production"]),
        "science": player.get("techs", raw["literacy"]),
        "land": max(0, raw["land"]),
        "gold": max(0, raw["gold"]),
        "military": max(0, raw["military"]),
    }


def rate(me: Optional[Stats], rivals: list[Optional[Stats]]) -> tuple[Optional[float], dict[str, float]]:
    """The rating and its parts. None stands for a civilization that is out of the game: it has nothing."""
    if not rivals:
        return None, {}
    parts = {}
    for stat in WEIGHTS:
        mine = me[stat] if me else 0
        average = sum(r[stat] if r else 0 for r in rivals) / len(rivals)
        # Nobody has any, for example no gold income on the first turn.
        parts[stat] = 100 * mine / (mine + average) if mine + average else 50.0
    return sum(WEIGHTS[s] * parts[s] for s in parts) / sum(WEIGHTS.values()), parts


def rank(me: Optional[Stats], rivals: list[Optional[Stats]], stat: str) -> int:
    mine = me[stat] if me else 0
    return 1 + sum((r[stat] if r else 0) > mine for r in rivals)
