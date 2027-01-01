"""The report as one HTML file with charts, for showing to people."""

from __future__ import annotations

import json
from html import escape
from pathlib import Path

from .compare import Comparison
from .text import Table, caution, checkpoints_table, comparison_table, outcome, runs_table

COLORS = 8  # page.html has this many series colors. Rows after that share the gray of the text.
TEXT_COLUMNS = {"Model and harness", "Run", "Outcome", "Harness version"}


def page(comparisons: list[Comparison], every: int) -> str:
    template = (Path(__file__).parent / "page.html").read_text(encoding="utf-8")
    return template.replace("<!--BODY-->", "\n".join(_section(c, every) for c in comparisons), 1)


def _color(index: int) -> str:
    return f"var(--s{index + 1})" if index < COLORS else "var(--ink-2)"


def _table(table: Table, colors: list[str] = []) -> str:
    header, rows = table
    text = [' class="text"' if name in TEXT_COLUMNS else "" for name in header]
    head = "".join(f"<th{c}>{escape(name)}</th>" for c, name in zip(text, header))
    body = ""
    for i, row in enumerate(rows):
        key = f'<span class="key" style="background:{colors[i]}"></span>' if colors else ""
        cells = [f"<td{c}>{key if j == 0 else ''}{escape(cell)}</td>" for j, (c, cell) in enumerate(zip(text, row))]
        body += f"<tr>{''.join(cells)}</tr>"
    return f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def _section(c: Comparison, every: int) -> str:
    colors = [_color(i) for i in range(len(c.rows))]
    runs = [r for row in c.rows for r in row.runs]
    html = [f"<h2>{escape(c.setup[:1].upper() + c.setup[1:])}</h2>", f'<div class="card">{_table(comparison_table(c), colors)}']
    if note := caution(c):
        html.append(f'<p class="quiet" style="margin-top:12px">{escape(note)}</p>')
    html.append("</div>")
    lines = [
        {"name": r.name, "color": color, "points": points}
        for row, color in zip(c.rows, colors) for r in row.runs
        if (points := [[s.turn, round(s.rating, 1)] for s in r.snapshots if s.rating is not None])
    ]
    if lines:
        legend = "".join(
            f'<span><span class="key" style="background:{color}"></span>{escape(row.group)}</span>'
            for row, color in zip(c.rows, colors)
        ) if len(c.rows) > 1 else ""
        html.append(
            '<div class="card"><h3>Rating by turn</h3><div class="quiet">One line for each game. The dashed line is the average rival.</div>'
            f'<div class="legend">{legend}</div><div class="chart" data-runs="{escape(json.dumps(lines))}"></div></div>'
        )
    html.append(f'<div class="card">{_table(runs_table(runs))}</div>')
    details = "".join(
        f"<details><summary>{escape(r.name)}: {escape(outcome(r))}</summary>"
        + (f'<p class="quiet">{escape(r.reason)}</p>' if r.reason else "")
        + f"{_table(checkpoints_table(r, every))}</details>"
        for r in runs if r.snapshots
    )
    if details:
        html.append(f'<div class="card"><h3>Each game at fixed turns</h3>{details}</div>')
    return "\n".join(html)
