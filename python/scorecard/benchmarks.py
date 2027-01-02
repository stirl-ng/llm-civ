"""What a healthy game has by certain turns. Quick checks for test runs, not the final rating.

These are floors, not goals. Good players' own numbers are the starting point, at about half their level or less:
on standard speed they have a capital of 7 to 9 and a second city of 2 to 4 by turn 50, and 30 to 40 science on
turn 50, 80 to 90 on turn 100 and 125 to 155 on turn 125
(https://forums.civfanatics.com/threads/are-these-good-benchmarks.526981).
Cities, workers, production and finished items are our judgement. Change any number here.
"""

from __future__ import annotations

# Turns are for quick speed, which our test games use. Other speeds stretch them.
SPEEDS = {"GAMESPEED_QUICK": 1.0, "GAMESPEED_STANDARD": 1.5, "GAMESPEED_EPIC": 2.25, "GAMESPEED_MARATHON": 4.5}

NAMES = ("cities", "citizens", "workers", "production", "science", "finished")

# turn: at least this much. "finished" counts the units and buildings that cities completed so far.
FLOORS = {
    25: {"cities": 1, "citizens": 4, "workers": 1, "production": 6, "science": 6, "finished": 4},
    40: {"cities": 2, "citizens": 8, "workers": 1, "production": 12, "science": 14, "finished": 8},
    50: {"cities": 3, "citizens": 12, "workers": 2, "production": 18, "science": 22, "finished": 12},
    75: {"cities": 3, "citizens": 20, "workers": 2, "production": 32, "science": 45, "finished": 20},
    100: {"cities": 4, "citizens": 30, "workers": 3, "production": 50, "science": 75, "finished": 30},
}

# A run falls short when it misses this many of the six, from turn 40 on.
CLEAR_MISSES = 4
FIRST_VERDICT = 40

# It then plays on for this many turns, so that the log shows how the failure develops. Then it is not worth more.
EXTRA_TURNS = 10


def checks(speed: str) -> dict[int, dict[str, int]]:
    """The floors by turn for a game speed."""
    return {round(turn * SPEEDS.get(speed, 1.0)): floors for turn, floors in FLOORS.items()}


def first_verdict(speed: str) -> int:
    return round(FIRST_VERDICT * SPEEDS.get(speed, 1.0))
