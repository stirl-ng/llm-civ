"""What the agent is told: the briefing, and the replies to its orders."""

from __future__ import annotations

import copy
import json

from game_server import views
from game_server.tests import screen_replies as replies
from game_server.tests.fake_dll import SNAPSHOTS
from game_server.tests.test_game_server import call, notification, playing, run, settle

START = {
    "civilization": "Russian Empire", "leader": "Catherine",
    "trait_description": "Strategic Resources provide +1 [ICON_PRODUCTION] Production.", "uniques": ["Cossack"],
}


def recorded(name: str) -> dict:
    return json.loads((SNAPSHOTS / f"{name}.json").read_text())


def with_unit(unit_id: int, **changes) -> dict:
    reply = recorded("get_units")
    for unit in reply["units"]:
        if unit["id"] == unit_id:
            unit.update(changes)
    return reply


def brute(**changes) -> dict:
    """Foreign presence with the barbarian at (51,18)."""
    reply = copy.deepcopy(next(r for r in replies.READS if r["type"] == "get_foreign_presence_result"))
    for unit in reply["units"]:
        if (unit["x"], unit["y"]) == (51, 18):
            unit.update(changes)
    return reply


def scene(tmp_path, play) -> None:
    async def scenario():
        async with playing(tmp_path) as (game, dll, client):
            await dll.connect()
            await settle()
            await play(game, dll, client)
    run(scenario())


def test_icons_become_words_only_where_a_word_is_missing():
    assert views.clean("+1 to these yields: [ICON_GOLD], [ICON_CULTURE], [ICON_PEACE]") == "+1 to these yields: Gold, Culture, Faith"
    assert views.clean("+2 [ICON_FOOD] Food in [COLOR_CYAN]every[ENDCOLOR] city") == "+2 Food in every city"


def test_about_says_who_the_player_is():
    text = views.about(START, 330)
    assert "You are Catherine, leader of the Russian Empire." in text
    assert "- Your trait: Strategic Resources provide +1 Production." in text
    assert "- Only you have: Cossack\n- Settings: 330 turns at most" in text
    newer = {**START, "unique_details": [{"name": "Cossack", "replaces": "Cavalry", "help": "Strong against the wounded."}],
             "difficulty": "Prince", "speed": "Quick", "map_size": "Duel"}
    text = views.about(newer, None)
    assert "- Only you have: Cossack, in place of Cavalry. Strong against the wounded." in text
    assert "- Settings: difficulty Prince, speed Quick, map size Duel" in text


def test_news_leaves_out_what_the_briefing_shows_elsewhere(tmp_path):
    async def play(_, dll, client):
        for text in ("Paris is ready for a new construction project!", "A Worker was killed"):
            await dll.push(**notification(12, text))
        await settle()
        _, text = await call(client, "get_briefing")
        assert "A Worker was killed" in text and "construction project" not in text, text
        _, text = await call(client, "get_events")
        assert "construction project" in text
    scene(tmp_path, play)


def test_worker_that_was_interrupted_is_reported(tmp_path):
    async def play(_, dll, client):
        dll.replies["unit_build"] = {
            "type": "unit_build_result", "success": True, "state_delta": {"x": 50, "y": 16}, "result": {"build_name": "BUILD_FARM"},
        }
        ok, text = await call(client, "build_improvement", unit_id=1056, build_type=2)
        assert ok and "Worker (unit 1056) at (50,16)" in text, text
        tile = {"x": 50, "y": 16, "available_builds": [{"build_name": "Farm", "build_type": 2}]}
        dll.replies["get_unit_build_options"] = {"type": "unit_build_options_result", "tiles": [tile]}
        _, text = await call(client, "get_briefing")
        assert "It stopped before this was done: farm" in text, text
        dll.replies["get_unit_build_options"] = {"type": "unit_build_options_result", "tiles": []}
        _, text = await call(client, "get_briefing")
        assert "Finished: farm" in text, text
    scene(tmp_path, play)


def test_refused_build_says_where_the_worker_is_and_what_it_can_build(tmp_path):
    async def play(_, dll, client):
        dll.replies["unit_build"] = {
            "type": "unit_build_result", "success": False, "error": {"code": "CANNOT_BUILD", "message": "Unit cannot build this improvement here"},
        }
        ok, text = await call(client, "build_improvement", unit_id=1056, build_type=3)
        assert not ok and "here. The unit stands on (50,16), which is Plains, Forest, Deer" in text, text
        assert text.endswith("with 2 moves left. It can build here: nothing now"), text
        tile = {"x": 50, "y": 16, "available_builds": [{"build_name": "Farm", "build_type": 2, "turns": 5}]}
        dll.replies["get_unit_build_options"] = {"type": "unit_build_options_result", "tiles": [tile]}
        _, text = await call(client, "build_improvement", unit_id=1056, build_type=3)
        assert text.endswith("It can build here: Farm (build_type 2, 5 turns)"), text
    scene(tmp_path, play)


def test_walk_that_ended_early_is_reported(tmp_path):
    async def play(_, dll, client):
        dll.replies["get_units"] = with_unit(1049, activity="MISSION", mission="MISSION_MOVE_TO", mission_target={"x": 40, "y": 18})
        _, text = await call(client, "move_unit", unit_id=1049, x=40, y=18)
        assert "on a mission: move to (40,18)" in text, text
        dll.replies["get_units"] = with_unit(1049)
        _, text = await call(client, "get_briefing")
        assert "It stopped on its way to (40,18)" in text, text
        dll.replies["get_units"] = with_unit(1049, x=40, y=18)
        _, text = await call(client, "get_briefing")
        assert "It has arrived" in text, text
    scene(tmp_path, play)


def test_explorer_that_ran_out_of_places_is_reported(tmp_path):
    async def play(_, dll, client):
        ok, _ = await call(client, "order_unit", unit_id=1049, order="auto_explore")
        assert ok
        _, text = await call(client, "get_briefing")
        assert "It no longer explores by itself" in text, text
        why = "This unit cannot reach any tile from which it would see something new. It cannot cross water"
        dll.replies["unit_auto_explore"] = {
            "type": "unit_auto_explore_result", "success": False, "error": {"code": "NOTHING_TO_EXPLORE", "message": why},
        }
        ok, text = await call(client, "order_unit", unit_id=1049, order="auto_explore")
        assert not ok and why in text, text
    scene(tmp_path, play)


def test_move_that_leads_nowhere_is_named(tmp_path):
    async def play(_, dll, client):
        ok, text = await call(client, "move_unit", unit_id=1049, x=40, y=18)
        assert ok and text.startswith("It is not on its way to (40,18), which is unexplored. Scout"), text
    scene(tmp_path, play)


def test_move_that_leads_nowhere_says_what_the_tile_is(tmp_path):
    async def play(_, dll, client):
        ok, text = await call(client, "move_unit", unit_id=1049, x=51, y=16)
        assert ok and text.startswith("It is not on its way to (51,16), which is Coast, Fish"), text
    scene(tmp_path, play)


def test_briefing_lists_what_is_open_but_does_not_hold_up_the_turn(tmp_path):
    async def play(_, dll, client):
        _, text = await call(client, "get_briefing")
        assert "Citizens focus on: default" in text and "Paris can buy 2 tiles now, from 30 gold" in text, text
        status = recorded("get_player_status")
        status["gold"]["current_times100"] = 4200
        status["trade_routes"] = {"international_used": 1, "international_available": 2}
        dll.replies["get_player_status"] = status
        city = recorded("get_city_1025")
        city["purchases"] = [{"yield": "gold", "cost": 40, "can_buy_now": True}, {"yield": "gold", "cost": 90, "can_buy_now": False},
                             {"yield": "faith", "cost": 30, "can_buy_now": True}, {"yield": "faith", "cost": 20, "can_buy_now": True}]
        city["tiles_for_sale"] = [{"cost": 40}, {"cost": 45}]
        dll.replies["get_city"] = city
        _, text = await call(client, "get_briefing")
        for line in ("Paris can buy 1 unit or building with gold now, from 40 gold (get_city)",
                     "Paris can buy 2 units and buildings with faith now, from 20 faith (get_city)",
                     "Paris can buy 1 tile now, from 40 gold (get_city)", "1 trade route not in use"):
            assert f"- {line}\n" in text, text
        dll.replies["get_city"] = {"type": "error", "code": "NO", "message": "No"}
        ok, _ = await call(client, "get_briefing")
        assert ok
    scene(tmp_path, play)


def test_attack_says_what_it_did(tmp_path):
    async def play(_, dll, client):
        seen = [brute(hit_points=70, max_hit_points=100), brute(hit_points=41, max_hit_points=100)]
        dll.replies["get_foreign_presence"] = lambda request: seen.pop(0)
        ok, text = await call(client, "city_attack", city_id=1025, x=51, y=18)
        assert ok and "Brute of Barbarians went from health 70 to 41/100." in text, text
        seen += [brute(hit_points=41, max_hit_points=100), {"type": "x", "map_width": 80, "units": [], "cities": []}]
        ok, text = await call(client, "ranged_attack", unit_id=1002, x=51, y=18)
        assert ok and "Brute of Barbarians is no longer there." in text, text
    scene(tmp_path, play)


def test_refused_attack_says_what_is_on_the_tile(tmp_path):
    async def play(_, dll, client):
        dll.replies["unit_ranged_attack"] = {
            "type": "unit_ranged_attack_result", "success": False, "error": {"code": "INVALID_TARGET", "message": "No"},
        }
        ok, text = await call(client, "ranged_attack", unit_id=1002, x=51, y=18)
        assert not ok and "INVALID_TARGET: No. At (51,18): nobody in sight there." in text, text
        dll.replies["get_foreign_presence"] = brute(hit_points=70, max_hit_points=100)
        ok, text = await call(client, "ranged_attack", unit_id=1002, x=51, y=18)
        assert not ok and "At (51,18): Brute of Barbarians is there." in text, text
    scene(tmp_path, play)


def test_unit_shows_its_strength_and_that_it_acts_by_itself():
    unit = next(u for u in recorded("get_units")["units"] if u["id"] == 1002)
    text = views.unit({**unit, "strength": 8, "automated": "explore"})
    assert "strength 8" in text and "exploring by itself" in text
    text = views.unit({**unit, "ranged_strength": 7, "range": 2}, "(51,18) Brute")
    assert "ranged 7 (range 2)" in text and text.endswith("can fire at (51,18) Brute")


def test_units_show_the_enemies_next_to_them(tmp_path):
    async def play(_, dll, client):
        dll.replies["get_foreign_presence"] = brute()
        for tool, args in (("get_briefing", {}), ("get_units", {}), ("order_unit", {"unit_id": 1049, "order": "fortify"})):
            _, text = await call(client, tool, **args)
            line = next(row for row in text.splitlines() if "Scout (unit 1049)" in row)
            # (50,18) is an even row, so (51,18) is its neighbor to the east.
            assert line.endswith("Next to it: (51,18) Brute"), line
        _, text = await call(client, "get_units")
        assert "(unit 1002) at (49,17), moves 2/2, strength 8, level 1, 0 XP. Two tiles away: (51,18) Brute" in text, text
        assert "Settler of Rome" not in text, "only enemies"
    scene(tmp_path, play)


def test_blocked_upgrade_says_why():
    from game_server.screens import unit_actions

    reply = {"unit_id": 7, "unit_name": "Archer", "actions": [], "upgrade_to": "Composite Bowman", "upgrade_cost": 110,
             "upgrade_blocked": "[COLOR_RED]You must be in your own territory.[ENDCOLOR]"}
    assert unit_actions(reply).endswith(
        "Upgrade to Composite Bowman for 110 gold is not possible now: You must be in your own territory.")


def test_choices_show_what_they_do():
    reply = recorded("get_city_production_1025")
    granary = {"id": 5, "name": "Granary", "turns": 6, "cost": 60, "progress": 12, "maintenance": 1, "yields": {"food": 2}, "help": "Keeps food."}
    text = views.production({**reply, "constructable_buildings": [granary]})
    assert "- Granary (item 5, 6 turns): 60 production, 12 done, 1 gold upkeep, +2 food. Keeps food." in text, text

    tree = {"id": 7, "name": "Collective Rule", "branch_id": 1, "help": "A free Settler."}
    open_branch = {"id": 1, "name": "Liberty"}
    text = views.policies({**recorded("get_available_policies"), "adoptable_policies": [tree], "unlockable_branches": [
        open_branch, {"id": 2, "name": "Tradition", "help": "+3 [ICON_CULTURE] Culture."}]})
    assert "- Collective Rule (policy 7, in Liberty): A free Settler." in text, text
    assert "- Tradition (branch 2): +3 Culture." in text and "- Liberty" not in text

    tile = {"x": 1, "y": 2, "available_builds": [{"build_name": "Farm", "build_type": 2, "turns": 6, "yield_change": {"food": 1}}]}
    assert views.build_options({"tiles": [tile]}) == "(1,2): Farm (build_type 2, 6 turns, +1 food)"


def test_research_options_come_when_there_is_something_to_choose(tmp_path):
    async def play(_, dll, client):
        _, text = await call(client, "get_briefing")
        assert "Researching: Sailing" in text and "You can research now" not in text, text
        techs = recorded("get_available_techs")
        techs["current_research"] = None
        techs["available_techs"] = [t for t in techs["available_techs"] if t["name"] != "Sailing"]
        dll.replies["get_available_techs"] = techs
        _, text = await call(client, "get_briefing")
        assert "Sailing is researched.\nResearching: nothing\nYou can research now:\n- " in text, text
    scene(tmp_path, play)


def test_memory_does_not_cross_into_an_older_save():
    from game_server.memory import Memory

    memory = Memory()
    memory.start_turn(1, 20)
    memory.moved(7, 3, 3)
    memory.start_turn(1, 21)
    assert memory.units
    memory.start_turn(1, 15)
    assert not memory.units
