"""The scorecard on logs made from replies of a real game (dlltest/snapshots/base)."""

from __future__ import annotations

import json
from copy import deepcopy

import pytest

from game_server.tests.fake_dll import GAME_ID, SNAPSHOTS
from play.tests.test_play import FakeCiv, play, ports  # noqa: F401 (ports is a fixture)
from scorecard.agent_logs import read_sessions
from scorecard.compare import compare, comparison_turn
from scorecard.page import page
from scorecard.rating import rate
from scorecard.runs import Run, find_runs, read_run
from scorecard.text import checkpoints_table, report


def snapshot(name):
    return json.loads((SNAPSHOTS / f"{name}.json").read_text())


def demographics(strength=1.0, without=()):
    """The recorded reply with this player's stats multiplied, and some players gone."""
    reply = deepcopy(snapshot("get_demographics"))
    reply["players"] = [p for p in reply["players"] if p["player_id"] not in without]
    for p in reply["players"]:
        if p["player_id"] == 0:
            p["stats"] = {k: v * strength for k, v in p["stats"].items()}
    return reply


def incoming(type_, **message):
    return {"direction": "incoming", "type": type_, **message}


def turn(number, **options):
    return [incoming("turn_start", player_id=0, turn=number), {"direction": "incoming", **demographics(**options)}]


def standings(**me):
    other = {"player_id": 1, "team": 1, "alive": True, "score": 300, "civ": "Rome", "cities": 3}
    return [{"player_id": 0, "team": 0, "alive": True, "score": 200, "civ": "France", "cities": 2, **me}, other]


def write_run(folder, entries, harness="claude", model="m", outcome="stopped", game_over=None, agent=(), **options):
    folder.mkdir(parents=True)
    with open(folder / f"game_{GAME_ID}.jsonl", "w") as f:
        f.writelines(json.dumps(e) + "\n" for e in entries)
    (folder / "agent_001.jsonl").write_text("".join(json.dumps(e) + "\n" for e in agent))
    last = [e["turn"] for e in entries if e["type"] == "turn_start"][-1]
    result = {
        "outcome": outcome, "reason": "why", "turn": last, "hours": 1.0, "game_id": GAME_ID, "player_id": 0,
        "game_over": game_over, "options": {"harness": harness, "model": model, "save": "a.Civ5Save", **options},
        "sessions": [{}], "restarts": [],
    }
    (folder / "result.json").write_text(json.dumps(result))
    return folder


def test_rating_scale():
    me = dict.fromkeys(("population", "production", "science", "land", "gold", "military"), 10)
    half = {k: 5 for k in me}
    assert rate(me, [me, me])[0] == 50
    assert rate(me, [half])[0] == pytest.approx(66.7, abs=0.1)
    assert rate(half, [me])[0] == pytest.approx(33.3, abs=0.1)
    assert rate(None, [me])[0] == 0  # eliminated
    assert rate(me, [None, me])[0] > 50  # a conquered rival counts as nothing
    assert rate({k: 0 for k in me}, [{k: 0 for k in me}])[0] == 50
    assert rate(me, [])[0] is None


def test_plain_counts_of_newer_dlls_win(tmp_path):
    reply = demographics()
    for p in reply["players"]:
        me = p["player_id"] == 0
        p.update(citizens=4 if me else 2, techs=6, science_per_turn=5 if me else 10)
    run = read_run(write_run(tmp_path / "a", [incoming("turn_start", player_id=0, turn=1), {"direction": "incoming", **reply}]))
    assert run.snapshots[0].parts["population"] == pytest.approx(66.7, abs=0.1)
    assert run.snapshots[0].parts["techs"] == 50
    assert run.snapshots[0].parts["science"] == pytest.approx(33.3, abs=0.1)


def test_logs_without_science_for_rivals_are_rated_on_the_rest():
    me = {"population": 1, "production": 1, "techs": 1, "land": 1, "gold": 1, "military": 1}
    rating, parts = rate(me, [me])
    assert rating == 50 and "science" not in parts


def test_counts_orders_refusals_and_forced_turns(tmp_path):
    def ask(number, type_, **reply):
        return [{"direction": "outgoing", "type": type_, "request_id": str(number)},
                incoming(reply.pop("type", "x_result"), request_id=str(number), **reply)]

    entries = [
        *turn(5), *ask(1, "get_units"), *ask(2, "move_unit", success=True), *ask(3, "move_unit", success=False),
        *ask(4, "choose_tech", type="error"), *ask(5, "get_cities", type="error"),
        *ask(6, "end_turn", type="error"), *ask(7, "force_end_turn", type="error"), *ask(8, "force_end_turn"), *turn(6),
    ]
    run = read_run(write_run(tmp_path / "a", entries))
    assert (run.orders, run.refused, run.end_turns_refused, run.forced_turns, run.turns) == (3, 2, 2, 1, 1)


def test_turns_lost_in_a_crash_are_dropped(tmp_path):
    hello = incoming("hello", player_id=0, turn=10)
    run = read_run(write_run(tmp_path / "a", [*turn(10), *turn(11, strength=9), hello, *turn(11, strength=1)]))
    assert [s.turn for s in run.snapshots] == [10, 11]
    assert run.snapshots[1].rating == pytest.approx(run.snapshots[0].rating)


@pytest.mark.parametrize("me, winner, expected", [
    ({}, 0, ("won", 2, "science")), ({}, 1, ("lost", 2, "science")), ({}, -1, ("lost", 2, None)),
    ({"alive": False}, -1, ("eliminated", 2, None)),
])
def test_outcomes(tmp_path, me, winner, expected):
    over = {"turn": 40, "winner_team": winner, "victory_type": "VICTORY_SCIENCE", "players": standings(**me)}
    run = read_run(write_run(tmp_path / "a", turn(39), outcome="finished", game_over=over))
    assert (run.outcome, run.place, run.victory) == expected
    assert run.at(300) is run.snapshots[-1]  # a game that is over keeps its rating


def test_eliminated_player_rates_zero(tmp_path):
    run = read_run(write_run(tmp_path / "a", [*turn(5), *turn(6, without=(0,))]))
    assert run.snapshots[-1].rating == 0


def test_comparison_turn_is_one_that_most_of_each_group_reached():
    def at(last, outcome="stopped"):
        return Run("r", last_turn=last, outcome=outcome)

    assert comparison_turn([[at(100), at(90), at(3)], [at(60)]]) == 60
    assert comparison_turn([[at(100), at(40)], [at(200)]]) == 40
    assert comparison_turn([[at(100, "won")], [at(150)]]) == 150
    assert comparison_turn([[at(100, "won")], [at(150, "lost")]]) == 150


def test_compares_within_a_setup_only(tmp_path):
    write_run(tmp_path / "strong", [*turn(1), *turn(2, strength=3)], model="good")
    write_run(tmp_path / "weak", [*turn(1), *turn(2, strength=0.3)], model="bad")
    write_run(tmp_path / "few", turn(1), model="good", tool_set="few")
    write_run(tmp_path / "other", turn(9), model="good", save="b.Civ5Save")
    first, second = sorted(compare(find_runs([tmp_path])), key=lambda c: c.setup)
    assert first.turn == 1 and {row.group for row in first.rows} == {
        "good in claude", "bad in claude", "good in claude, few tools"
    }
    assert second.setup == "save b.Civ5Save"


def test_a_new_game_and_its_first_save_compare_and_later_saves_do_not(tmp_path):
    new = {"save": None, "new_game": {"world": "WORLDSIZE_DUEL", "speed": "GAMESPEED_QUICK", "difficulty": "HANDICAP_PRINCE"}}
    write_run(tmp_path / "new", turn(0), **new)
    write_run(tmp_path / "save", turn(0))
    write_run(tmp_path / "later", turn(50), save="t50.Civ5Save")
    by_size = sorted(compare(find_runs([tmp_path])), key=lambda c: len(c.rows[0].runs))
    assert [len(c.rows[0].runs) for c in by_size] == [1, 2]
    assert by_size[1].setup.startswith("duel map") and by_size[0].setup == "save t50.Civ5Save"


def test_own_figures_come_from_the_last_turn_that_has_them(tmp_path):
    own = [{"direction": "incoming", **snapshot(n)} for n in ("get_player_status", "get_cities")]
    write_run(tmp_path / "a", [*turn(0), *own, *turn(1), *own, *turn(2)])
    (comparison,) = compare(find_runs([tmp_path]))
    row = comparison.rows[0]
    assert (comparison.turn, row.own("science", 2), row.own("citizens", 2), row.own("cities", 2)) == (2, 5, 2, 1)
    assert [r[0] for r in checkpoints_table(row.runs[0], 25)[1]] == ["0", "1", "2"]


def test_runs_with_different_tools_get_their_own_rows(tmp_path):
    def init(*tools):
        return [{"type": "system", "subtype": "init", "model": "m", "tools": ["Read", *tools]}]

    for name, commit, tools in (("a", "old", ["mcp__civ5__x"]), ("b", "new", ["mcp__civ5__x", "mcp__civ5__y"])):
        folder = write_run(tmp_path / name, turn(1), agent=init(*tools))
        result = json.loads((folder / "result.json").read_text())
        (folder / "result.json").write_text(json.dumps({**result, "commit": commit}))
    (comparison,) = compare(find_runs([tmp_path]))
    assert {row.group for row in comparison.rows} == {"m in claude, version old", "m in claude, version new"}


def test_settings_of_the_agent_split_rows_but_harness_updates_do_not(tmp_path):
    new = {"prompt": "game", "context": 200000, "provider": "anthropic"}
    write_run(tmp_path / "old", turn(1))
    for name, effort, version in (("a", "low", "1"), ("b", "high", "1"), ("c", "high", "2")):
        folder = write_run(tmp_path / name, turn(1), effort=effort, **new)
        result = json.loads((folder / "result.json").read_text())
        (folder / "result.json").write_text(json.dumps({**result, "harness_version": version}))
    (comparison,) = compare(find_runs([tmp_path]))
    assert {row.group: len(row.runs) for row in comparison.rows} == {
        "m in claude, default effort, default context, harness prompt": 1,
        "m in claude, low effort, 200,000 tokens of context, game prompt only": 1,
        "m in claude, high effort, 200,000 tokens of context, game prompt only": 2,
    }


def test_claude_usage_with_a_session_that_was_cut_off(tmp_path):
    usage = {"input_tokens": 1, "cache_read_input_tokens": 9, "output_tokens": 5}
    call = {"type": "assistant", "message": {"id": "a", "usage": usage, "content": [{"type": "tool_use"}]}}
    failed = {"type": "user", "message": {"content": [{"type": "tool_result", "is_error": True}]}}
    init = {"type": "system", "subtype": "init", "model": "claude-x", "tools": ["Read"]}
    whole = [init, call, call, failed, {"type": "result", "usage": usage, "total_cost_usd": 0.5}]
    for name, entries in (("agent_001", whole), ("agent_002", [init, call, call])):
        (tmp_path / f"{name}.jsonl").write_text("\n".join(map(json.dumps, entries)) + '\n{"half a li')
    total = read_sessions(sorted(tmp_path.iterdir()), "claude")
    assert (total.model, total.input_tokens, total.output_tokens, total.cost) == ("claude-x", 20, 10, 0.5)
    assert (total.tool_calls, total.tool_errors, total.exact) == (4, 1, False)


def test_codex_and_pi_usage(tmp_path):
    codex, pi = tmp_path / "codex.jsonl", tmp_path / "pi.jsonl"
    codex.write_text("\n".join(map(json.dumps, [
        {"type": "item.completed", "item": {"type": "mcp_tool_call", "status": "failed"}},
        {"type": "turn.completed", "usage": {"input_tokens": 7, "cached_input_tokens": 3, "output_tokens": 2}},
    ])))
    message = {"role": "assistant", "model": "p", "usage": {
        "input": 1, "cacheRead": 2, "cacheWrite": 3, "output": 4, "cost": {"total": 0.1}}}
    pi.write_text("\n".join(map(json.dumps, [
        {"type": "tool_execution_end", "isError": False}, {"type": "message_end", "message": message},
    ])))
    a, b = read_sessions([codex], "codex"), read_sessions([pi], "pi")
    assert (a.input_tokens, a.output_tokens, a.tool_calls, a.tool_errors, a.exact) == (7, 2, 1, 1, True)
    assert (b.model, b.input_tokens, b.output_tokens, b.cost, b.tool_calls) == ("p", 6, 4, 0.1, 1)


def test_reads_what_the_driver_writes(monkeypatch, tmp_path, ports):  # noqa: F811
    """A whole run against the stand-in for Civ V, so a change in the driver's files shows here."""
    play(monkeypatch, tmp_path, ports, FakeCiv(ports[0], last_turn=20))
    run = read_run(tmp_path)
    assert (run.first_turn, run.last_turn, run.harness) == (12, 21, "fake")
    assert run.snapshots[0].rating is not None and run.snapshots[0].citizens == 2
    assert run.setup == "duel map, quick speed, prince, 2 civs, 2 city-states"


def test_reports_escape_names_and_survive_empty_runs(tmp_path):
    write_run(tmp_path / "a", turn(1), model="<script>x</script>")
    write_run(tmp_path / "b", [incoming("turn_start", player_id=0, turn=1)], outcome="failed")
    comparisons = compare(find_runs([tmp_path]))
    html = page(comparisons, 25)
    assert "<script>x" not in html and "&lt;script&gt;x" in html
    assert "failed" in report(comparisons, 25)
