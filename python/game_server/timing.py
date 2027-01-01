"""Where the wall-clock time of each turn goes (STI-18), from the game's own log.

    python -m game_server.timing RUN_FOLDER_OR_LOG [--json]

It only reads the log, so it changes nothing for the agent. A turn lasts from
its turn_start to the next one, and each moment of it counts once:

- agent: no tool call is open. The model thinks, or the harness works. The server cannot tell them apart.
- server: a tool call is open, but the game has nothing to answer.
- game: the game is answering a command.
- others: the turn is over, and the other civilizations move.

Time in which the game was closed, before a restart, is left out.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Optional

Message = dict[str, Any]
Span = tuple[float, float]

PHASES = ("agent", "server", "game", "others")


@dataclass
class Turn:
    number: int
    start: float
    end: Optional[float] = None  # None while the turn, or the log of it, goes on
    waits: list[Span] = field(default_factory=list)  # the other civilizations move
    seconds: dict[str, float] = field(default_factory=dict)
    tool_calls: int = 0
    commands: int = 0

    @property
    def total(self) -> float:
        return sum(self.seconds.values())


@dataclass
class Report:
    turns: list[Turn]
    commands: dict[str, list[float]]  # game command -> seconds of each answer
    tools: dict[str, list[float]]


def read(path: Path) -> list[Message]:
    entries = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError:
            continue  # the last line of a run that was killed
    return entries


def _covered(spans: Iterable[Span], start: float, end: float) -> float:
    """Seconds of start..end that lie in at least one span."""
    total, at = 0.0, start
    for a, b in sorted(spans):
        a, b = max(a, at), min(b, end)
        if b > a:
            total += b - a
            at = b
    return total


def measure(entries: list[Message]) -> Report:
    turns: list[Turn] = []
    turn: Optional[Turn] = None
    ended: Optional[float] = None  # when the game accepted the end of the current turn
    asked: dict[str, tuple[str, float]] = {}
    game: list[Span] = []
    tools: list[Span] = []
    commands: dict[str, list[float]] = defaultdict(list)
    tool_times: dict[str, list[float]] = defaultdict(list)
    last = 0.0

    def close(at: float) -> None:
        nonlocal turn, ended
        if turn:
            turn.end = at
            if ended is not None:
                turn.waits.append((ended, at))
            turns.append(turn)
        turn = ended = None

    for entry in entries:
        now = datetime.fromisoformat(entry["timestamp"]).timestamp()
        kind, direction = entry.get("type"), entry.get("direction")
        request = str(entry.get("request_id"))
        if direction == "tool":
            tools.append((now - entry["seconds"], now))
            tool_times[entry["tool"]].append(entry["seconds"])
        elif direction == "outgoing":
            asked[request] = (kind or "", now)
        else:
            if request in asked:
                command, sent = asked.pop(request)
                game.append((sent, now))
                commands[command].append(now - sent)
            if kind == "hello":
                asked.clear()
                # The same turn goes on after a lost connection. Another turn means a load.
                if turn is None or entry.get("turn") != turn.number:
                    close(last)
                    if entry.get("turn_active"):
                        turn = Turn(entry["turn"], now)
            elif kind == "turn_start":
                if turn is None or entry["turn"] != turn.number:
                    close(now)
                    turn = Turn(entry["turn"], now)
            elif kind in ("turn_end_ack", "force_end_turn_ack"):
                ended = now
            elif kind == "turn_end_cancelled" and turn and ended is not None:
                turn.waits.append((ended, now))
                ended = None
            elif kind == "game_over":
                close(now)
        last = now
    close(last)

    for t in turns:
        waits = _covered(t.waits, t.start, t.end)
        # Each moment counts once. The end_turn call stays open while the others move.
        with_game = _covered(t.waits + game, t.start, t.end)
        with_tools = _covered(t.waits + game + tools, t.start, t.end)
        t.seconds = {
            "agent": t.end - t.start - with_tools, "server": with_tools - with_game,
            "game": with_game - waits, "others": waits,
        }
        t.tool_calls = sum(t.start <= end <= t.end for _, end in tools)
        t.commands = sum(t.start <= end <= t.end for _, end in game)
    return Report(turns, dict(commands), dict(tool_times))


def _slowest(title: str, times: dict[str, list[float]], top: int = 10) -> list[str]:
    lines = ["", f"{title:<28}{'calls':>7}{'total s':>10}{'mean s':>9}{'max s':>9}"]
    for name, values in sorted(times.items(), key=lambda item: -sum(item[1]))[:top]:
        lines.append(f"{name:<28}{len(values):>7}{sum(values):>10.1f}{sum(values) / len(values):>9.3f}{max(values):>9.3f}")
    return lines


def text(report: Report) -> str:
    if not report.turns:
        return "The log has no turn."
    lines = [f"{'turn':>5}{'total s':>10}" + "".join(f"{p:>9}" for p in PHASES) + f"{'tools':>7}{'commands':>10}"]
    for t in report.turns:
        lines.append(
            f"{t.number:>5}{t.total:>10.1f}" + "".join(f"{t.seconds[p]:>9.1f}" for p in PHASES)
            + f"{t.tool_calls:>7}{t.commands:>10}"
        )
    total = sum(t.total for t in report.turns)
    sums = {p: sum(t.seconds[p] for t in report.turns) for p in PHASES}
    lines.append(f"{'all':>5}{total:>10.1f}" + "".join(f"{sums[p]:>9.1f}" for p in PHASES))
    if total:
        lines.append(f"{'':>15}" + "".join(f"{sums[p] / total:>9.0%}" for p in PHASES))
    return "\n".join(lines + _slowest("game command", report.commands) + _slowest("tool", report.tools))


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m game_server.timing", description="Show where the time of each turn goes.")
    parser.add_argument("path", type=Path, help="a game_*.jsonl log, or a folder with some, such as a run folder")
    parser.add_argument("--json", action="store_true", help="print JSON, one object for each game")
    args = parser.parse_args()
    logs = sorted(args.path.glob("game_*.jsonl")) if args.path.is_dir() else [args.path]
    logs = [p for p in logs if p.stem != "game_None"]  # lines from before a game was connected
    if not logs or not all(p.exists() for p in logs):
        sys.exit(f"No game_*.jsonl log at {args.path}")
    for log in logs:
        report = measure(read(log))
        if args.json:
            turns = [{"turn": t.number, "seconds": t.seconds, "tool_calls": t.tool_calls, "commands": t.commands} for t in report.turns]
            print(json.dumps({"log": log.name, "turns": turns, "commands": report.commands, "tools": report.tools}))
        else:
            print(f"{log.name}\n{text(report)}\n")


if __name__ == "__main__":
    main()
