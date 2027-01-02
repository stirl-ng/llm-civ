"""python -m scorecard.checkup: is a test run healthy, and where does the play drop off?

Reads only the game log, so it also works on a run that is still going. falls_short() is for a driver that
wants to end a hopeless test run early.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from statistics import mean
from typing import Any, Callable, Iterable, Optional

from . import benchmarks
from .agent_logs import read_jsonl
from .text import number, render

Message = dict[str, Any]

WINDOW = 10  # turns in one row of the activity table
WORKERS = ("Worker", "Work Boats", "Workboat")
# Orders that leave a unit where it is. A turn with only these, or none, is a turn without a move in the game.
PASSIVE = ("unit_skip", "unit_sleep", "unit_fortify", "unit_alert", "unit_heal")
ORDER_TYPES = {0: "unit", 1: "building", 2: "project", 3: "process"}


@dataclass
class Making:
    """What a city makes, as last seen or ordered."""

    kind: str
    id: Optional[int]
    name: str = ""
    progress: int = 0

    def same(self, other: Optional[Making]) -> bool:
        return other is not None and self.kind == other.kind and (None in (self.id, other.id) or self.id == other.id)


@dataclass
class Switch:
    """An item that was dropped before it was finished. Its progress is kept until the city goes back to it."""

    name: str
    left: int  # the production in it, 0 once the city went back to it


@dataclass
class Turn:
    number: int
    cities: Optional[list[Message]] = None  # as they were when the turn started, like the units
    units: Optional[list[Message]] = None
    science: Optional[float] = None
    gold: Optional[float] = None
    rivals: list[Message] = field(default_factory=list)
    orders: list[str] = field(default_factory=list)  # the ones that the game accepted
    attackers: set[int] = field(default_factory=set)
    switched: list[Switch] = field(default_factory=list)
    founded: int = 0  # cities
    disbanded: list[str] = field(default_factory=list)
    finished: list[str] = field(default_factory=list)
    idle_cities: int = 0
    tiles_seen: Optional[int] = None


@dataclass
class Row:
    """The activity in a few turns."""

    first: int
    last: int
    orders: float  # per turn, without the passive ones
    empty_turns: int
    finished: int
    switched: int
    left: int  # production in items that were never gone back to
    new_cities: int
    new_tiles: int  # where a unit stood for the first time
    idle_units: Optional[float]  # share of the military units' turns without a move or an attack
    idle_workers: Optional[float]
    gold: Optional[float]


def read_turns(entries: Iterable[Message], player_id: Optional[int] = None) -> list[Turn]:
    turns: dict[int, Turn] = {}
    making: dict[int, Optional[Making]] = {}
    dropped: dict[tuple[int, str, Optional[int]], Switch] = {}
    asked: dict[str, Message] = {}
    turn: Optional[Turn] = None
    for entry in entries:
        kind = entry.get("type") or ""
        if entry.get("direction") == "outgoing":
            asked[str(entry.get("request_id"))] = entry
            continue
        if kind in ("hello", "turn_start"):
            if player_id is None:
                player_id = entry.get("player_id")
            if kind == "turn_start" and entry.get("player_id") != player_id:
                continue
            if turn is None or turn.number != entry["turn"]:
                if turn is not None and entry["turn"] < turn.number:  # a crash, and back to an autosave
                    turns = {n: t for n, t in turns.items() if n < entry["turn"]}
                    making = {}
                turn = turns.setdefault(entry["turn"], Turn(entry["turn"]))
            continue
        if turn is None:
            continue
        if kind == "cities_result" and entry.get("player_id") == player_id:
            _see_cities(turn, entry["cities"], making)
        elif kind == "units_result" and entry.get("player_id", player_id) == player_id:
            turn.units = turn.units or entry["units"]
        elif kind == "player_status_result" and entry.get("player_id") == player_id and turn.science is None:
            turn.science = entry["science"]["per_turn_times100"] / 100
            turn.gold = entry["gold"]["current_times100"] / 100
        elif kind == "demographics_result" and not turn.rivals:
            turn.rivals = [p for p in entry["players"] if p["player_id"] != player_id]
        elif kind == "visible_tiles_result":
            turn.tiles_seen = len(entry["tiles"])
        request = asked.pop(str(entry.get("request_id")), None)
        if request and kind != "error" and entry.get("success") is not False:
            _take_order(turn, request, making, dropped)
    played = [turns[n] for n in sorted(turns)]
    # A run that stops at a turn limit stops before the agent sees that turn.
    if played and played[-1].cities is None and not played[-1].orders:
        played.pop()
    _count_founded(played)
    return played


def _count_founded(turns: list[Turn]) -> None:
    """A city shows first in the list of the next turn, so the turn of the order to settle counts."""
    known = 0
    for before, turn in zip([None, *turns], turns):
        if turn.cities is None:
            continue
        new = len(turn.cities) - known
        known = len(turn.cities)
        if new > 0:
            ordered = before is not None and "unit_found_city" in before.orders
            (before if ordered else turn).founded += new


def _see_cities(turn: Turn, cities: list[Message], making: dict[int, Optional[Making]]) -> None:
    first_look = turn.cities is None
    if first_look:
        turn.cities = cities
    for city in cities:
        item = city.get("production")
        now = None
        if item:
            now = Making(item["type"], item.get(f"{item['type']}_type"), item["name"], item["progress"])
        before = making.get(city["id"])
        # Only an order changes what a city makes, or the end of the work. Orders update `making` at once.
        if first_look and before and before.kind != "process" and not before.same(now):
            turn.finished.append(before.name)
        if first_look and (now is None or now.kind == "none"):
            turn.idle_cities += 1
        making[city["id"]] = now


def _take_order(
    turn: Turn, request: Message, making: dict[int, Optional[Making]],
    dropped: dict[tuple[int, str, Optional[int]], Switch],
) -> None:
    kind = request["type"]
    if kind.startswith("get_") or kind in ("end_turn", "force_end_turn", "ping"):
        return
    turn.orders.append(kind)
    if kind == "unit_ranged_attack":
        turn.attackers.add(request["unit_id"])
    if kind == "unit_delete":
        names = {u["id"]: u["unit_type_name"] for u in turn.units or []}
        turn.disbanded.append(names.get(request["unit_id"], "a unit"))
    if kind == "set_city_production":
        city, before = request["city_id"], making.get(request["city_id"])
        new = Making(ORDER_TYPES.get(request["order_type"], "?"), request["item_id"])
        if again := dropped.pop((city, new.kind, new.id), None):
            again.left = 0
        if before and not before.same(new):
            if before.progress > 0 and before.kind != "process":
                switch = Switch(before.name, before.progress)
                turn.switched.append(switch)
                dropped[city, before.kind, before.id] = switch
            making[city] = new
        elif not before:
            making[city] = new


def activity(turns: list[Turn], window: int = WINDOW) -> list[Row]:
    rows, stood = [], set()
    places: dict[int, tuple[int, int]] = {}
    start = turns[0].number // window * window if turns else 0
    while turns and start <= turns[-1].number:
        part = [t for t in turns if start <= t.number < start + window]
        start += window
        if not part:
            continue
        new_tiles, still, workers_still = 0, [], []
        for t in part:
            here = {u["id"]: (u["x"], u["y"]) for u in t.units or []}
            new_tiles += len(set(here.values()) - stood)
            stood |= set(here.values())
            for u in t.units or []:
                if u["id"] not in places:
                    continue
                waits = here[u["id"]] == places[u["id"]]
                if u["unit_type_name"] in WORKERS:
                    workers_still.append(waits and not u.get("build_name") and u["activity"] != "MISSION")
                elif u["is_combat_unit"]:
                    still.append(waits and u["id"] not in t.attackers)
            places = here if t.units is not None else places
        moves = [sum(o not in PASSIVE for o in t.orders) for t in part]
        rows.append(Row(
            part[0].number, part[-1].number, mean(moves), moves.count(0), sum(len(t.finished) for t in part),
            sum(len(t.switched) for t in part), sum(s.left for t in part for s in t.switched),
            sum(t.founded for t in part), new_tiles,
            mean(still) if still else None, mean(workers_still) if workers_still else None, part[-1].gold,
        ))
    return rows


def drop_offs(rows: list[Row]) -> list[str]:
    """Where something fell below half of its earlier level, and was there for two rows taken together."""
    found = []
    measures: dict[str, Callable[[Row], float]] = {
        "orders": lambda r: r.orders,
        "new tiles reached": lambda r: r.new_tiles / (r.last - r.first + 1),
        "finished units and buildings": lambda r: r.finished / (r.last - r.first + 1),
    }
    full = [r for r in rows if r.last - r.first + 1 >= WINDOW / 2]
    for name, value in measures.items():
        for i in range(2, len(full) - 1):
            level = mean(value(r) for r in full[:i])
            if level > 0 and value(full[i]) < level / 2 and value(full[i]) + value(full[i + 1]) < level:
                found.append(f"{name} dropped off from turn {full[i].first}: {value(full[i]):.1f} per turn, {level:.1f} before")
                break
    return found


def measured(turns: list[Turn], at: int) -> Optional[dict[str, float]]:
    """The benchmarked numbers on a turn, or the nearest turn just before it. None: the run did not get there."""
    done = [t for t in turns if t.number <= at and t.cities is not None and t.units is not None]
    if not done or done[-1].number < at - 2:
        return None
    t = done[-1]
    return {
        "cities": len(t.cities),
        "citizens": sum(c["population"] for c in t.cities),
        "workers": sum(u["unit_type_name"] in WORKERS for u in t.units),
        "production": sum(c["yields_per_turn"]["production_times100"] for c in t.cities) / 100,
        "science": t.science or 0,
        "finished": sum(len(x.finished) for x in turns if x.number <= t.number),
    }


def misses(turns: list[Turn], speed: str) -> dict[int, list[str]]:
    """For each check that the run reached: what is below the floor."""
    result = {}
    for at, floors in benchmarks.checks(speed).items():
        if have := measured(turns, at):
            result[at] = [f"{name} {have[name]:.0f} of {least}" for name, least in floors.items() if have[name] < least]
    return result


def falls_short(log: Path, speed: str = "GAMESPEED_QUICK", player_id: Optional[int] = None) -> Optional[str]:
    """Why the run so far is not worth going on with, or None. Judges only the last check that it reached."""
    reached = misses(read_turns(read_jsonl(log), player_id), speed)
    if not reached:
        return None
    at, missed = list(reached.items())[-1]
    if at < benchmarks.first_verdict(speed) or len(missed) < benchmarks.CLEAR_MISSES:
        return None
    return f"below the benchmarks of turn {at}: {', '.join(missed)}"


# --- The report ------------------------------------------------------------


def report(name: str, turns: list[Turn], speed: str) -> str:
    header = ["Turn", *benchmarks.NAMES, "Rival's cities", "Rival's citizens", "Below"]
    rows = []
    for at, floors in benchmarks.checks(speed).items():
        have = measured(turns, at)
        if have is None:
            continue
        cells = [f"{have[n]:.0f} / {floors[n]}" for n in benchmarks.NAMES]
        rivals = next((t.rivals for t in reversed(turns) if t.number <= at and t.rivals), [])
        for stat in ("cities", "citizens"):  # only newer DLLs send these
            values = [p[stat] for p in rivals if stat in p]
            cells.append(number(mean(values), 1) if values else "–")
        rows.append([str(at), *cells, str(sum(have[n] < floors[n] for n in benchmarks.NAMES))])
    table = activity(turns)
    activity_header = [
        "Turns", "Orders per turn", "Turns without one", "Finished", "Switched early", "Production left in those",
        "New cities", "New tiles", "Military standing still", "Workers standing still", "Gold",
    ]
    activity_rows = [[
        f"{r.first}-{r.last}", number(r.orders, 1), str(r.empty_turns), str(r.finished), str(r.switched), str(r.left),
        str(r.new_cities), str(r.new_tiles), _percent(r.idle_units), _percent(r.idle_workers), number(r.gold),
    ] for r in table]
    switched = [f"turn {t.number}: {', '.join(s.name for s in t.switched)}" for t in turns if t.switched]
    founded = [str(t.number) for t in turns for _ in range(t.founded)]
    disbanded = [f"turn {t.number}: {', '.join(t.disbanded)}" for t in turns if t.disbanded]
    notes = drop_offs(table) or ["No drop-off: nothing stayed below half of its earlier level."]
    seen = [f"turn {t.number}: {t.tiles_seen}" for t in turns if t.tiles_seen is not None]
    notes.append(f"New cities on turns: {', '.join(founded) or 'none'}")
    if switched:
        notes.append("Switched before it was finished: " + "; ".join(switched))
    if disbanded:
        notes.append("Units it disbanded: " + "; ".join(disbanded))
    if seen:
        notes.append("Tiles revealed: " + "; ".join(seen[:: max(1, len(seen) // 8)]))
    parts = [f"# {name}", "Measured / floor", render((header, rows)) if rows else "The run reached no check.",
             render((activity_header, activity_rows)), "\n".join(f"- {n}" for n in notes)]
    return "\n\n".join(parts)


def _percent(value: Optional[float]) -> str:
    return "–" if value is None else f"{100 * value:.0f}%"


def main() -> int:
    parser = argparse.ArgumentParser(prog="scorecard.checkup", description=__doc__.splitlines()[0])
    parser.add_argument("paths", nargs="+", type=Path, help="run folders or game_*.jsonl logs")
    parser.add_argument("--speed", choices=benchmarks.SPEEDS, help="default: from result.json, or quick")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    for path in args.paths:
        logs = [path] if path.is_file() else sorted(path.glob("game_*.jsonl"))
        result = path / "result.json"
        settings = json.loads(result.read_text(encoding="utf-8")) if result.exists() else {}
        speed = args.speed or (settings.get("options", {}).get("new_game") or {}).get("speed", "GAMESPEED_QUICK")
        for log in logs:
            turns = read_turns(read_jsonl(log), settings.get("player_id"))
            if turns:
                print(report(f"{path.name}, {log.stem}" if len(logs) > 1 else path.name, turns, speed), end="\n\n")
                if why := falls_short(log, speed, settings.get("player_id")):
                    print(f"CLEARLY FALLS SHORT: {why}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
