"""The checkup on made-up turns in the shape of the DLL's replies."""

from __future__ import annotations

import json

import pytest

from scorecard.checkup import activity, drop_offs, falls_short, misses, read_turns, report
from scorecard.tests.test_scorecard import incoming

GRANARY, WARRIOR = ("building", 40, "Granary"), ("unit", 83, "Warrior")


def making(item, progress=10):
    kind, number, name = item
    return {"type": kind, f"{kind}_type": number, "name": name, "progress": progress, "turns_left": 3, "cost": 40}


def turn(number, item=GRANARY, progress=10, cities=1, population=2, units=(), science=5):
    city = {"population": population, "yields_per_turn": {"production_times100": 600},
            "production": making(item, progress) if item else None}
    return [
        incoming("turn_start", player_id=0, turn=number),
        incoming("player_status_result", player_id=0, science={"per_turn_times100": science * 100},
                 gold={"current_times100": 5000}),
        incoming("cities_result", player_id=0, cities=[{"id": i, **city} for i in range(cities)]),
        incoming("units_result", player_id=0, units=list(units)),
    ]


def unit(number, x, name="Warrior", **more):
    return {"id": number, "x": x, "y": 0, "unit_type_name": name, "is_combat_unit": name != "Worker",
            "activity": "AWAKE", **more}


def order(kind, ok=True, **args):
    number = f"{kind}{args}"
    return [{"direction": "outgoing", "type": kind, "request_id": number, **args},
            incoming(f"{kind}_result", request_id=number, success=ok)]


def make(item, ok=True):
    return order("set_city_production", ok, city_id=0, order_type={"unit": 0, "building": 1}[item[0]], item_id=item[1])


def test_a_switch_is_not_a_finish_and_a_finish_is_not_a_switch():
    turns = read_turns([
        *turn(1), *make(WARRIOR, ok=False), *make(GRANARY),  # refused, and the same again: nothing changes
        *turn(2), *make(WARRIOR),  # dropped with 10 in it
        *turn(3, WARRIOR, 5),
        *turn(4, None), *make(GRANARY),  # the warrior is done
        *turn(5, GRANARY, 0), *make(WARRIOR),  # nothing was in it yet
    ])
    assert [[s.name for s in t.switched] for t in turns] == [[], ["Granary"], [], [], []]
    assert [t.finished for t in turns] == [[], [], [], ["Warrior"], []]
    assert turns[1].switched[0].left == 0  # the city went back to it on turn 4
    assert turns[3].idle_cities == 1


def test_production_left_behind_counts_once():
    turns = read_turns([*turn(1), *make(WARRIOR), *make(GRANARY), *turn(2, GRANARY, 15), *make(WARRIOR), *turn(3, WARRIOR)])
    assert activity(turns)[0].left == 15 and activity(turns)[0].switched == 2


def test_cities_count_on_the_turn_they_were_founded_and_the_unplayed_last_turn_does_not_count():
    turns = read_turns([
        *turn(0, cities=0, units=[unit(1, 0), unit(7, 3, "Settler")]), *order("unit_found_city", unit_id=7),
        *order("unit_delete", unit_id=1), *turn(1), incoming("turn_start", player_id=0, turn=2),
    ])
    assert [(t.number, t.founded) for t in turns] == [(0, 1), (1, 0)]
    assert turns[0].disbanded == ["Warrior"]


def test_units_and_workers_that_stand_still():
    at_work = {"build_name": "BUILD_FARM", "activity": "MISSION"}
    (row,) = activity(read_turns([
        *turn(1, units=[unit(1, 0), unit(2, 0), unit(3, 5, "Worker"), unit(4, 6, "Worker")]),
        *turn(2, units=[unit(1, 1), unit(2, 0), unit(3, 5, "Worker", **at_work), unit(4, 6, "Worker")]),
    ]))
    assert (row.idle_units, row.idle_workers, row.new_tiles) == (0.5, 0.5, 4)


def test_passive_orders_do_not_count():
    (row,) = activity(read_turns([*turn(1), *order("unit_skip", unit_id=1), *turn(2), *order("move_unit", unit_id=1)]))
    assert (row.orders, row.empty_turns) == (0.5, 1)


def test_finds_where_orders_drop_off():
    entries = []
    for n in range(80):
        entries += turn(n)
        for i in range(4 if n < 40 else 1):
            entries += order("move_unit", unit_id=i, n=n)
    found = drop_offs(activity(read_turns(entries)))
    assert len(found) == 1 and found[0].startswith("orders dropped off from turn 40")
    assert not drop_offs(activity(read_turns(entries[: 40 * 12])))


def test_a_crash_rewinds(tmp_path):
    turns = read_turns([*turn(8), *turn(9), *order("move_unit", unit_id=1), *turn(8), *turn(9)])
    assert [(t.number, t.orders) for t in turns] == [(8, []), (9, [])]


def log(tmp_path, entries):
    path = tmp_path / "game_1.jsonl"
    path.write_text("".join(json.dumps(e) + "\n" for e in entries))
    return path


def test_falls_short_only_from_turn_40_and_only_clearly(tmp_path):
    poor = [e for n in range(41) for e in turn(n)]
    assert falls_short(log(tmp_path, poor[: 30 * 4])) is None  # too early to say
    assert "cities 1 of 2" in falls_short(log(tmp_path, poor))
    assert falls_short(log(tmp_path, poor), "GAMESPEED_STANDARD") is None  # turn 40 is early there
    fair = [e for n in range(41) for e in turn(n, cities=2, population=5, science=20)]
    assert falls_short(log(tmp_path, fair)) is None
    assert 50 not in misses(read_turns(fair), "GAMESPEED_QUICK")


def test_report_shows_checks_and_activity():
    text = report("run", read_turns([e for n in range(41) for e in turn(n)]), "GAMESPEED_QUICK")
    assert "1 / 2" in text and "40-40" in text


@pytest.mark.parametrize("entries", [[], turn(1)[:1]])
def test_survives_empty_logs(entries):
    assert isinstance(report("run", read_turns(entries), "GAMESPEED_QUICK"), str)
