"""The checkup on made-up turns in the shape of the DLL's replies."""

from __future__ import annotations

import json

import pytest

from scorecard.checkup import activity, drop_offs, failures, judge, misses, read_turns, report, story
from scorecard.tests.test_scorecard import incoming
from scorecard.thoughts import read_thoughts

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
    assert turns[0].disbanded == {1: "Warrior"}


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


def test_a_failing_run_gets_ten_more_turns(tmp_path):
    poor = [turn(n) for n in range(60)]
    def after(n, turns=poor, speed="GAMESPEED_QUICK"):
        return judge(log(tmp_path, [e for t in turns[: n + 1] for e in t]), speed)

    assert after(39) is None  # too early to say
    assert after(40).since == 40 and "cities 1 of 2" in str(after(40)) and not after(49).hopeless
    assert after(50).hopeless
    assert after(50, speed="GAMESPEED_STANDARD") is None  # turn 40 comes later there


def test_a_run_that_catches_up_starts_over(tmp_path):
    better = [turn(n, cities=2, population=5, science=20) if 45 <= n < 50 else turn(n) for n in range(60)]
    turns = read_turns([e for t in better for e in t])
    assert [(f.since, f.until) for f in failures(turns, "GAMESPEED_QUICK")] == [(40, 44), (50, 59)]
    assert 75 not in misses(turns, "GAMESPEED_QUICK")


def test_fog_of_war_units_and_refusals():
    def fog(mine, theirs):
        return incoming("demographics_result", map_tiles=900, visible_enemies=2, players=[
            {"player_id": 0, "revealed_tiles": mine}, {"player_id": 1, "revealed_tiles": theirs}])

    entries = []
    for n in range(20):
        units = [unit(1, 0), unit(2, n % 2)] + ([unit(3, 9)] if n < 5 else [])
        entries += [*turn(n, units=units), fog(50 + 5 * n, 200)]
    entries += order("move_unit", ok=False, unit_id=1)
    turns = read_turns(entries)
    first, second = activity(turns)
    assert (first.cleared, second.cleared, second.revealed, second.rivals_revealed) == (95, 50, 145, 200)
    assert (second.parked, first.lost, first.back_and_forth, second.refused) == (1, 1, 8, 1)
    assert "Enemies in sight: 2" in story(turns, [], 19, 19) and "refused  move_unit" in story(turns, [], 19, 19)


def test_thoughts_are_put_on_their_turn(tmp_path):
    def claude(*blocks, kind="assistant"):
        return {"type": kind, "message": {"content": list(blocks)}}

    def briefing(number, call):
        return claude({"type": "tool_result", "tool_use_id": call, "content": [{"type": "text", "text": f"# Turn {number} (x)"}]}, kind="user")

    entries = [
        claude({"type": "tool_use", "id": "a", "name": "mcp__civ5__end_turn", "input": {}}), briefing(7, "a"),
        claude({"type": "thinking", "thinking": "Where is my scout?"}, {"type": "text", "text": "Hm."},
               {"type": "tool_use", "id": "b", "name": "Write", "input": {"file_path": "/x/notes.md", "content": "plan"}}),
        claude({"type": "tool_use", "id": "c", "name": "Read", "input": {}}), briefing(99, "c"),  # its own notes
        claude({"type": "text", "text": "Still turn 7."}),
    ]
    (tmp_path / "agent_001.jsonl").write_text("".join(json.dumps(e) + "\n" for e in entries))
    found = [(t.turn, t.kind, t.text) for t in read_thoughts(tmp_path, "claude")]
    assert found == [(7, "thinks", "Where is my scout?"), (7, "says", "Hm."), (7, "writes", "notes.md: plan"),
                     (7, "says", "Still turn 7.")]
    assert "thinks   Where [...]" in story(read_turns(turn(7)), read_thoughts(tmp_path, "claude"), 7, 7, limit=8)


def test_report_shows_checks_and_activity():
    text = report("run", read_turns([e for n in range(41) for e in turn(n)]), "GAMESPEED_QUICK")
    assert "1 / 2" in text and "40-40" in text


@pytest.mark.parametrize("entries", [[], turn(1)[:1]])
def test_survives_empty_logs(entries):
    assert isinstance(report("run", read_turns(entries), "GAMESPEED_QUICK"), str)
