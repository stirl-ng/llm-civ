"""Reads one run folder of `python -m play`, or a bare game log, into a Run."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from . import rating
from .agent_logs import Usage, read_jsonl, read_sessions

Message = dict[str, Any]

# Without a snapshot for the exact turn, one this many turns older still counts.
MAX_GAP = 10


@dataclass
class Snapshot:
    """Where the game stood at the start of one turn."""

    turn: int
    rating: Optional[float] = None
    parts: dict[str, float] = field(default_factory=dict)
    ranks: dict[str, int] = field(default_factory=dict)
    players: int = 0
    cities: Optional[int] = None
    citizens: Optional[int] = None
    science: Optional[float] = None  # per turn, like the three below
    culture: Optional[float] = None
    gold: Optional[float] = None
    tourism: Optional[float] = None


@dataclass
class Run:
    name: str
    harness: str = "unknown"
    model: str = "unknown"
    tool_set: str = "all"
    setup: str = "unknown"  # the map, rivals and speed, or the save: only runs with the same setup compare
    game_id: Optional[int] = None  # the seed of the map
    commit: Optional[str] = None
    harness_version: Optional[str] = None
    conditions: dict[str, str] = field(default_factory=dict)  # effort, context, prompt and provider, in words
    without: frozenset[str] = frozenset()  # game tools that were taken away
    details: str = ""  # what tells this run's row from others of the same model. compare.py sets it
    outcome: str = "no result"
    reason: str = ""
    victory: Optional[str] = None
    place: Optional[int] = None  # by Civ's own score, at the end of the game
    first_turn: Optional[int] = None
    last_turn: Optional[int] = None
    hours: Optional[float] = None
    restarts: int = 0
    sessions: int = 0
    orders: int = 0  # commands that change the game
    refused: int = 0  # orders that the game did not accept
    end_turns_refused: int = 0
    forced_turns: int = 0
    usage: Usage = field(default_factory=Usage)
    snapshots: list[Snapshot] = field(default_factory=list)

    @property
    def group(self) -> str:
        """What is compared: the harness with its model, the tools it had, and what else differed."""
        name = f"{self.model} in {self.harness}"
        if self.tool_set != "all":
            name += f", {self.tool_set} tools"
        return f"{name}, {self.details}" if self.details else name

    @property
    def over(self) -> bool:
        return self.outcome in ("won", "lost", "eliminated")

    @property
    def turns(self) -> int:
        return max(0, (self.last_turn or 0) - (self.first_turn or 0))

    def at(self, turn: int) -> Optional[Snapshot]:
        """The snapshot for a turn. A game that is over keeps its last one."""
        rated = [s for s in self.snapshots if s.turn <= turn and s.rating is not None]
        if not rated or not self.over and turn - rated[-1].turn > MAX_GAP:
            return None
        return rated[-1]

    def own(self, turn: int) -> Optional[Snapshot]:
        """Like at(), for the player's own figures. The last turn often has none, because nobody played it."""
        seen = [s for s in self.snapshots if s.turn <= turn and s.cities is not None and s.science is not None]
        if not seen or not self.over and turn - seen[-1].turn > MAX_GAP:
            return None
        return seen[-1]


def find_runs(paths: list[Path]) -> list[Run]:
    """Every run in the given folders. A path can be a run, a folder of runs, or a game log."""
    runs = []
    for path in paths:
        if path.is_file():
            runs.append(read_run(path.parent, log=path))
        elif _is_run(path):
            runs.append(read_run(path))
        else:
            runs += [read_run(p) for p in sorted(path.iterdir()) if p.is_dir() and _is_run(p)]
    return runs


def _is_run(folder: Path) -> bool:
    return (folder / "result.json").exists() or any(folder.glob("game_*.jsonl"))


def read_run(folder: Path, log: Optional[Path] = None) -> Run:
    """`log` reads that game log alone, without the result and the agent logs beside it."""
    result: Message = {}
    if log is None and (folder / "result.json").exists():
        result = json.loads((folder / "result.json").read_text(encoding="utf-8"))
    log = log or _game_log(folder, result.get("game_id"))
    run = Run(log.stem if log and not result else folder.name)
    options = result.get("options") or {}
    run.harness = options.get("harness") or run.harness
    run.tool_set = options.get("tool_set") or run.tool_set
    run.setup = _setup(options)
    run.conditions = _conditions(options)
    run.without = frozenset(options.get("without") or ())
    run.harness_version = result.get("harness_version")
    run.game_id = result.get("game_id")
    run.commit = result.get("commit")
    run.hours = result.get("hours")
    run.restarts = len(result.get("restarts") or [])
    run.sessions = len(result.get("sessions") or [])
    if result:
        run.usage = read_sessions(sorted(folder.glob("agent_*.jsonl")), run.harness)
    # The name that the harness reports is exact. The option can be an alias, such as "sonnet".
    run.model = run.usage.model or options.get("model") or run.model

    game_over = None
    player_id = result.get("player_id")
    if log:
        player_id, game_over = _read_game(run, log, player_id)
    game_over = result.get("game_over") or game_over
    if not run.last_turn or result.get("turn", -1) > run.last_turn:
        run.last_turn = result.get("turn", run.last_turn)
    if game_over:
        _set_outcome(run, game_over, player_id)
    elif result:
        run.outcome, run.reason = result["outcome"], result.get("reason", "")
    return run


def _game_log(folder: Path, game_id: Optional[int]) -> Optional[Path]:
    if game_id is not None and (path := folder / f"game_{game_id}.jsonl").exists():
        return path
    # A run that lost its first game to a crash before any autosave has a second log.
    logs = [p for p in folder.glob("game_*.jsonl") if p.stem != "game_None"]
    return max(logs, key=lambda p: p.stat().st_mtime, default=None)


def _conditions(options: Message) -> dict[str, str]:
    """Runs from before these settings were recorded used the harness's own prompt and defaults."""
    provider = options.get("provider") or {"claude": "anthropic", "codex": "openai"}.get(options.get("harness", ""))
    context = options.get("context")
    return {
        "effort": f"{options.get('effort') or 'default'} effort",
        "context": f"{context:,} tokens of context" if context else "default context",
        "prompt": "game prompt only" if options.get("prompt") == "game" else "harness prompt",
        "provider": f"from {provider or 'the default provider'}",
    }


def _setup(options: Message) -> str:
    if options.get("save"):
        return f"save {options['save']}"
    game = options.get("new_game")
    if not game:
        return "unknown"
    words = [str(game.get(k, "?")).split("_", 1)[-1].lower() for k in ("world", "speed", "difficulty")]
    text = f"{words[0]} map, {words[1]} speed, {words[2]}, {game.get('players')} civs, {game.get('city_states')} city-states"
    return text + (f", as {game['civ'].split('_', 1)[-1].title()}" if game.get("civ") else "")


def _set_outcome(run: Run, game_over: Message, player_id: Optional[int]) -> None:
    players = game_over.get("players") or []
    me = next((p for p in players if p["player_id"] == player_id), None)
    run.last_turn = max(run.last_turn or 0, game_over.get("turn") or 0)
    winner = game_over.get("winner_team", -1)
    if me is None:
        run.outcome = "game over"  # the message does not say how this player did
        return
    run.place = 1 + sum(p["score"] > me["score"] for p in players)
    if me["team"] == winner:
        run.outcome = "won"
    else:
        run.outcome = "lost" if me["alive"] else "eliminated"
    if winner >= 0:
        run.victory = (game_over.get("victory_type") or "").removeprefix("VICTORY_").replace("_", " ").lower() or None


def _read_game(run: Run, log: Path, player_id: Optional[int]) -> tuple[Optional[int], Optional[Message]]:
    """Fill in the turns and the counts. Return the player and the end of the game, if the log has it."""
    turn: Optional[int] = None
    demographics: dict[int, Message] = {}
    status: dict[int, Message] = {}
    cities: dict[int, Message] = {}
    asked: dict[str, str] = {}  # request_id -> command
    game_over = None
    for entry in read_jsonl(log):
        kind = entry.get("type") or ""
        request = str(entry.get("request_id"))
        if entry.get("direction") == "outgoing":
            asked[request] = kind
            if kind == "force_end_turn":
                run.forced_turns += 1
            elif kind != "end_turn" and not kind.startswith("get_"):
                run.orders += 1
            continue
        if kind in ("hello", "turn_start"):
            if player_id is None:
                player_id = entry.get("player_id")
            if kind == "turn_start" and entry.get("player_id") != player_id:
                continue
            turn = entry["turn"]
            if run.first_turn is None:
                run.first_turn = turn
            # After a crash the game goes on from an autosave. What came later was not kept.
            for seen in (demographics, status, cities):
                for later in [t for t in seen if t > turn]:
                    del seen[later]
        elif kind == "game_over":
            game_over = entry
        elif kind == "demographics_result" and turn is not None:
            demographics.setdefault(turn, entry)
        elif kind in ("player_status_result", "cities_result") and turn is not None:
            if entry.get("player_id") == player_id:
                (status if kind == "player_status_result" else cities).setdefault(turn, entry)
        if kind == "error" or entry.get("success") is False:
            command = asked.get(request, "")
            if command in ("end_turn", "force_end_turn"):
                run.end_turns_refused += 1
                run.forced_turns -= command == "force_end_turn"
            elif command and not command.startswith("get_"):
                run.refused += 1
    run.last_turn = turn
    run.snapshots = _snapshots(player_id, demographics, status, cities)
    return player_id, game_over


def _snapshots(
    me: Optional[int], demographics: dict[int, Message], status: dict[int, Message], cities: dict[int, Message]
) -> list[Snapshot]:
    snapshots = []
    rivals: set[int] = set()
    for turn in sorted({*demographics, *status, *cities}):
        s = Snapshot(turn)
        if reply := demographics.get(turn):
            # A civilization that was there before and is not any more has been conquered.
            stats = {p["player_id"]: rating.stats(p) for p in reply["players"] if p.get("alive", True)}
            rivals |= {p["player_id"] for p in reply["players"]} - {me}
            others = [stats.get(r) for r in rivals]
            s.rating, s.parts = rating.rate(stats.get(me), others)
            s.ranks = {stat: rating.rank(stats.get(me), others, stat) for stat in s.parts}
            s.players = 1 + len(rivals)
        if reply := status.get(turn):
            s.science = reply["science"]["per_turn_times100"] / 100
            s.culture = reply["culture"]["per_turn_times100"] / 100
            s.gold = reply["gold"]["per_turn_times100"] / 100
            s.tourism = reply["tourism"]["per_turn"]
        if reply := cities.get(turn):
            s.cities = len(reply["cities"])
            s.citizens = sum(c["population"] for c in reply["cities"])
        snapshots.append(s)
    return snapshots
