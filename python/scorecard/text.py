"""The report for the terminal, and the number formats that the HTML report shares."""

from __future__ import annotations

from typing import Any, Optional

from .compare import WON, Comparison, Row
from .runs import Run

Table = tuple[list[str], list[list[str]]]  # header, rows


def number(value: Optional[float], digits: int = 0) -> str:
    return "–" if value is None else f"{value:,.{digits}f}"


def compact(value: Optional[float], exact: bool = True) -> str:
    if value is None:
        return "–"
    text = f"{value / 1e6:.1f}M" if value >= 1e6 else f"{value / 1e3:.0f}K" if value >= 1e3 else f"{value:.0f}"
    return text if exact else f"~{text}"


def share(part: float, whole: float) -> str:
    return f"{100 * part / whole:.0f}%" if whole else "–"


def money(run: Run) -> str:
    if run.usage.cost is None:
        return "–"
    return f"{'' if run.usage.exact else '>'}${run.usage.cost:.2f}"


def outcome(run: Run) -> str:
    text = run.outcome
    if run.outcome == WON and run.victory:
        text += f" ({run.victory})"
    elif run.victory:
        text += f" to a {run.victory} victory"
    if run.place:
        text += f", place {run.place}"
    return text


def spread(row: Row) -> str:
    if len(row.ratings) < 2:
        return "–"
    return f"{min(row.ratings):.0f} to {max(row.ratings):.0f}"


def comparison_table(comparison: Comparison) -> Table:
    header = [
        "Model and harness", f"Rating, turn {comparison.turn}", "Lowest to highest", "Runs rated", "Won", "Finished",
        "Science", "Citizens", "Cities", "Orders per turn", "Orders refused", "Turn ends refused",
        "Tokens per turn", "Minutes per turn",
    ]
    rows = []
    for row in comparison.rows:
        tokens = sum(r.usage.input_tokens + r.usage.output_tokens for r in row.runs)
        hours = [r for r in row.runs if r.hours is not None]
        minutes = 60 * sum(r.hours for r in hours)
        turns = sum(r.turns for r in hours)
        exact = all(r.usage.exact for r in row.runs)
        rows.append([
            row.group, number(row.rating), spread(row), f"{len(row.ratings)} of {len(row.runs)}",
            str(sum(r.outcome == WON for r in row.runs)), str(sum(r.over for r in row.runs)),
            number(row.own("science", comparison.turn), 1), number(row.own("citizens", comparison.turn), 1),
            number(row.own("cities", comparison.turn), 1),
            number(row.per_turn(row.total("orders")), 1), share(row.total("refused"), row.total("orders")),
            number(row.per_turn(row.total("end_turns_refused")), 2),
            compact(row.per_turn(tokens) if tokens else None, exact), number(minutes / turns if turns else None, 1),
        ])
    return header, rows


def runs_table(runs: list[Run]) -> Table:
    header = ["Run", "Model and harness", "Outcome", "Turns", "Rating at the end", "Hours", "Cost", "Agent starts", "Game restarts", "Harness version"]
    rows = []
    for r in runs:
        end = r.at(r.last_turn or 0)
        rows.append([
            r.name, r.group, outcome(r), f"{number(r.first_turn)} to {number(r.last_turn)}",
            number(end.rating if end else None), number(r.hours, 1), money(r), str(r.sessions), str(r.restarts), r.harness_version or "–",
        ])
    return header, rows


def checkpoints_table(run: Run, every: int) -> Table:
    """One row each `every` turns, the last one, and the last one with the player's own figures. Ranks are among the civilizations in the game."""
    header = [
        "Turn", "Rating", "Cities", "Citizens", "Science", "Culture", "Gold",
        *(f"{name} rank" for name in ("Population", "Production", "Science", "Techs", "Land", "Gold", "Military")),
    ]
    wanted, due = [], None
    last = [run.snapshots[-1], run.own(run.last_turn or 0)] if run.snapshots else []
    for s in run.snapshots:
        if due is None or s.turn >= due or any(s is x for x in last):
            wanted.append(s)
            due = (s.turn // every + 1) * every
    rows = []
    for s in wanted:
        ranks = [f"{s.ranks[k]} of {s.players}" if k in s.ranks else "–"
                 for k in ("population", "production", "science", "techs", "land", "gold", "military")]
        rows.append([
            str(s.turn), number(s.rating), number(s.cities), number(s.citizens),
            number(s.science, 1), number(s.culture, 1), number(s.gold, 1), *ranks,
        ])
    return header, rows


def caution(comparison: Comparison) -> Optional[str]:
    """What the numbers cannot show yet."""
    if len(comparison.rows) > 1 and any(len(row.ratings) < 3 for row in comparison.rows):
        return "Some rows have fewer than 3 rated runs, so chance can explain the difference."
    return None


def render(table: Table) -> str:
    lines = [table[0], *table[1]]
    widths = [max(len(line[i]) for line in lines) for i in range(len(table[0]))]
    return "\n".join("  ".join(cell.ljust(w) for cell, w in zip(line, widths)).rstrip() for line in lines)


def report(comparisons: list[Comparison], every: int) -> str:
    parts: list[Any] = []
    for c in comparisons:
        runs = [r for row in c.rows for r in row.runs]
        parts += [f"# {c.setup}", render(comparison_table(c)), caution(c), render(runs_table(runs))]
        parts += [f"{r.name}\n{render(checkpoints_table(r, every))}" for r in runs if r.snapshots]
    parts.append("Rating: 50 is level with the average rival, 67 twice as strong, 33 half as strong.")
    return "\n\n".join(p for p in parts if p)
