"""The time of each turn, from a log with known times."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from game_server import timing
from game_server.tests.fake_dll import GAME_ID
from game_server.tests.test_game_server import call, playing, run, settle


def log(*entries: tuple) -> list[dict]:
    start = datetime(2027, 1, 1)
    return [
        {"timestamp": (start + timedelta(seconds=at)).isoformat(), "direction": direction, "type": kind, **fields}
        for at, direction, kind, fields in entries
    ]


def test_each_moment_counts_once():
    report = timing.measure(log(
        (0, "incoming", "hello", dict(turn=5, turn_active=True)),
        # The agent thinks for 10 s, then a call of 3 s in which the game answers for 2 s.
        (10.5, "outgoing", "get_units", dict(request_id="1")),
        (12.5, "incoming", "units_result", dict(request_id="1")),
        (13, "tool", "tool_call", dict(tool="get_units", ok=True, seconds=3)),
        # 7 s later it ends the turn: 1 s until the game accepts, then 20 s for the others.
        (20, "outgoing", "end_turn", dict(request_id="2")),
        (21, "incoming", "turn_end_ack", dict(request_id="2", turn=5)),
        (41, "incoming", "turn_start", dict(turn=6)),
        # The same call then reads the next briefing for 2 s.
        (41, "outgoing", "get_cities", dict(request_id="3")),
        (43, "incoming", "cities_result", dict(request_id="3")),
        (43, "tool", "tool_call", dict(tool="end_turn", ok=True, seconds=23)),
        (50, "incoming", "game_over", {}),
    ))
    five, six = report.turns
    assert five.seconds == pytest.approx(dict(agent=17, server=1, game=3, others=20))
    assert six.seconds == pytest.approx(dict(agent=7, server=0, game=2, others=0))
    assert (five.total, six.total) == pytest.approx((41, 9))
    assert (five.tool_calls, five.commands) == (1, 2)
    assert report.commands["get_units"] == pytest.approx([2])


def test_cancelled_end_of_turn_goes_back_to_the_agent():
    (turn,) = timing.measure(log(
        (0, "incoming", "turn_start", dict(turn=5)),
        (1, "incoming", "turn_end_ack", dict(turn=5)),
        (3, "incoming", "turn_end_cancelled", dict(turn=5)),
        (10, "incoming", "notification", {}),
    )).turns
    assert turn.seconds == pytest.approx(dict(agent=8, server=0, game=0, others=2))


def test_time_with_the_game_closed_is_left_out():
    report = timing.measure(log(
        (0, "incoming", "turn_start", dict(turn=5)),
        (4, "incoming", "notification", {}),
        (500, "incoming", "hello", dict(turn=3, turn_active=True)),
        (502, "incoming", "notification", {}),
    ))
    assert [(t.number, t.total) for t in report.turns] == [(5, 4), (3, 2)]


def test_a_real_exchange_adds_up(tmp_path):
    async def scenario():
        async with playing(tmp_path) as (game, dll, client):
            await dll.connect()
            await settle()
            await call(client, "get_units")
            await call(client, "end_turn", turn=12, code=game.turn_code(12))
            await call(client, "end_turn", turn=13, code=game.turn_code(13))
    run(scenario())
    report = timing.measure(timing.read(tmp_path / f"game_{GAME_ID}.jsonl"))
    assert [t.number for t in report.turns] == [12, 13, 14]
    assert all(seconds >= -1e-6 for t in report.turns for seconds in t.seconds.values())
    assert set(report.tools) == {"get_units", "end_turn"}
    assert "others" in timing.text(report)
