"""Puts runs side by side: one row for each model, harness and tool set, in games with the same setup."""

from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import mean
from typing import Optional

from .runs import Run

WON = "won"


@dataclass
class Row:
    group: str
    runs: list[Run]
    ratings: list[float]  # of the runs that reached the turn of the comparison

    @property
    def rating(self) -> Optional[float]:
        return mean(self.ratings) if self.ratings else None

    def own(self, field: str, turn: int) -> Optional[float]:
        """The mean of one of the player's own figures, over the runs that reached the turn."""
        values = [getattr(s, field) for r in self.runs if (s := r.own(turn))]
        return mean(values) if values else None

    def total(self, field: str) -> float:
        return sum(getattr(r, field) for r in self.runs)

    def per_turn(self, value: float) -> Optional[float]:
        turns = self.total("turns")
        return value / turns if turns else None


@dataclass
class Comparison:
    setup: str
    turn: int  # where the ratings are read
    rows: list[Row]  # best first


def compare(runs: list[Run]) -> list[Comparison]:
    setups: dict[str, list[Run]] = {}
    join_same_starts(runs)
    name_differences(runs)
    for run in runs:
        setups.setdefault(run.setup, []).append(run)
    return [_compare(setup, same) for setup, same in setups.items()]


def join_same_starts(runs: list[Run]) -> None:
    """Give runs that began on the same turn of the same map one setup.

    A new game and its turn-0 save are the same start, although their options differ.
    """
    starts: dict[tuple[int, int], list[Run]] = {}
    for run in runs:
        if run.game_id is not None and run.first_turn is not None:
            starts.setdefault((run.game_id, run.first_turn), []).append(run)
    for same in starts.values():
        # The settings of the new game say more than the name of a save.
        setup = min((r.setup for r in same), key=lambda s: (s.startswith("save "), s))
        for run in same:
            run.setup = setup


def name_differences(runs: list[Run]) -> None:
    """Give runs of one model, harness and tool set their own rows when something else about the agent differed.

    Only what differs is named, so that the rows stay short. The tool set is a label that somebody has to set,
    so the tools themselves are checked too, and the code version tells them apart.
    """
    groups: dict[str, list[Run]] = {}
    for run in runs:
        groups.setdefault(run.group, []).append(run)
    for group in groups.values():
        differing = [k for k in group[0].conditions if len({r.conditions[k] for r in group}) > 1]
        offered = {frozenset(t for t in r.usage.tools if t.startswith("mcp__")) for r in group} - {frozenset()}
        other_tools = len(offered) > 1 or len({r.without for r in group}) > 1
        for run in group:
            details = [run.conditions[k] for k in differing]
            if other_tools:
                details.append(f"version {run.commit or 'unknown'}")
                if run.without:
                    details.append("without " + " ".join(sorted(run.without)))
            run.details = ", ".join(details)


def _compare(setup: str, runs: list[Run]) -> Comparison:
    groups: dict[str, list[Run]] = {}
    for run in runs:
        groups.setdefault(run.group, []).append(run)
    turn = comparison_turn(list(groups.values()))
    rows = []
    for name, members in groups.items():
        ratings = [s.rating for r in members if (s := r.at(turn)) and s.rating is not None]
        rows.append(Row(name, members, ratings))
    rows.sort(key=lambda row: -(row.rating if row.rating is not None else -1))
    return Comparison(setup, turn, rows)


def comparison_turn(groups: list[list[Run]]) -> int:
    """The latest turn that more than half of each group's runs reached.

    Everybody starts level, and strength grows apart with time. So a rating on turn 30 and one on
    turn 200 do not compare. A game that is over counts as having reached every turn.
    """
    reaches = []
    for group in groups:
        reached = sorted((math.inf if r.over else r.last_turn or 0 for r in group), reverse=True)
        reaches.append(reached[len(reached) // 2])
    turn = min(reaches, default=0)
    if turn == math.inf:
        turn = max(r.last_turn or 0 for group in groups for r in group)
    return int(turn)
