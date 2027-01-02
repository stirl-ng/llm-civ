"""The tools for the game's other screens, end to end against the fake DLL."""

from __future__ import annotations

import pytest

from game_server import screens, views
from game_server.tests import screen_replies as replies
from game_server.tests.test_game_server import call, playing, run, settle

VIEWS = [
    ("get_unit_actions", {"unit_id": 1060}, replies.UNIT_ACTIONS, (
        "- COMMAND_UPGRADE: Upgrade. Upgrade this unit. Becomes Swordsman for 80 gold. You have 37.",
        "Targets: (51,18)", "Needs x and y of a tile.",
        "- (54,17) Geneva (Geneva), international, connection 0, per turn your: +3.5 gold; their: +1 gold",
    )),
    ("get_settle_sites", {}, replies.SETTLE_SITES, (
        "12 explored tiles allow a city", "- (45,15): 100 (coast, river, fresh water)", "- (47,22): 60",
    )),
    ("get_city", {"city_id": 1025}, replies.CITY, (
        "Border growth: 6.5/15 culture, next tile in 5 turns", "Citizens focus on: default",
        "Palace, Market (0/1 Merchant)", "- (50,17): 2 food, 2 production, 1 gold", "- (51,17): no yields",
        "The city can attack: (51,18)", "For sale for gold: Warrior (unit_type 75) 200 (not now)",
        "For sale for faith: Shrine (building_type 12) 120", "- (52,17): 50 gold, 1 food, 2 gold",
    )),
    ("get_diplomacy", {}, replies.DIPLOMACY, (
        "Rome (player 1), led by Augustus Caesar: score 70, Ancient Era, seems guarded, they denounced you, you cannot declare war now",
        "China (player 2), led by Wu Zetian: score 55, Ancient Era, AT WAR with you", "Not met yet: 3",
        "Geneva (player 22), religious, friendly: influence 15, ally of Rome (influence 65)",
        "Kabul (player 23): influence -60, AT WAR with you",
        "Quest: destroy a barbarian camp at (44,12), 20 turns left", "Quest: gain the most faith, you 3, leader 9",
        "Quest: build a wonder: Pyramids", "Actions: gift_small (250 gold for 20 influence); pledge_protection",
    )),
    ("get_resources", {}, replies.RESOURCES, ("Luxury resources: none", "Iron: 3 available of 4, 1 used, 2 from city-states")),
    ("get_victory_progress", {}, replies.VICTORY, (
        "Turn 12 of 500. Your score: 61.", "SS Booster (needs Robotics): you 1/3, Rome 2",
        "Paris, founded by France, held by France", "influential over 0 of the 5", "Rome: exotic, 12%",
        "You have 2 votes.", "The World Congress does not exist yet.",
    )),
    ("get_tech_tree", {}, replies.TECH_TREE, (
        "- Sailing (tech 8), 55 science, can be researched now. Needs Agriculture. Unlocks Trireme, reveals Fish",
        "## Medieval Era",
    )),
]


def dll_replies(dll) -> None:
    for reply in replies.READS:
        dll.replies[reply["type"].removesuffix("_result")] = reply


@pytest.mark.parametrize("tool,args,reply,expected", VIEWS, ids=[v[0] for v in VIEWS])
def test_view(tmp_path, tool, args, reply, expected):
    async def scenario():
        async with playing(tmp_path) as (_, dll, client):
            dll_replies(dll)
            await dll.connect()
            await settle()
            ok, text = await call(client, tool, **args)
            assert ok, text
            for part in expected:
                assert part in text, f"{part!r} not in:\n{text}"
    run(scenario())


def test_tech_tree_by_era(tmp_path):
    async def scenario():
        async with playing(tmp_path) as (_, dll, client):
            dll_replies(dll)
            await dll.connect()
            await settle()
            _, text = await call(client, "get_tech_tree", era="medieval")
            assert "Theology" in text and "Sailing" not in text
            _, text = await call(client, "get_tech_tree")
            assert "Agriculture (tech 0)" not in text
            _, text = await call(client, "get_tech_tree", include_known=True)
            assert "Agriculture (tech 0), 20 science, known" in text
            _, text = await call(client, "get_tech_tree", era="bronze")
            assert text == "No technology matches. Eras: Ancient Era, Medieval Era"
    run(scenario())


def test_briefing_and_map_show_foreign_units_and_cities(tmp_path):
    async def scenario():
        async with playing(tmp_path) as (_, dll, client):
            dll_replies(dll)
            await dll.connect()
            await settle()
            _, text = await call(client, "get_briefing")
            brute = "Brute of Barbarians (player 63), at war with you, strength 8, health 70/100"
            assert f"- (51,18): {brute}, distance 1" in text, text
            assert "- (40,17): Settler of Rome (player 1), embarked" in text
            assert text.index("Brute") < text.index("Settler of Rome"), "nearest first"
            assert "capital Rome of Rome (player 1), in fog" in text
            assert "city-state Geneva of Geneva (player 22), population 3, strength 12.5, health 200/200" in text
            _, text = await call(client, "get_map", x=51, y=18, radius=1)
            assert brute in text, text
    run(scenario())


def test_map_shows_yields_owner_and_wonder(tmp_path):
    tile = dict(x=5, y=5, plot_type=2, terrain_type=0, feature_type=12, feature_name="Mt. Fuji", is_hills=False,
                is_mountain=False, is_water=False, is_visible=True, owner_id=1, owner_name="Rome",
                yields=dict(gold=2, culture=3, faith=5))

    async def scenario():
        async with playing(tmp_path) as (_, dll, client):
            dll.replies["get_visible_tiles"] = {
                "type": "visible_tiles_result", "map_width": 80, "map_height": 52, "tiles": [tile],
            }
            await dll.connect()
            await settle()
            _, text = await call(client, "get_map", x=5, y=5)
            for part in ("Mt. Fuji", "owned by Rome (player 1)", "2 gold+3 culture+5 faith"):
                assert part in text, text
    run(scenario())


ORDERS = [
    ("do_unit_action", dict(unit_id=1060, action="MISSION_ESTABLISH_TRADE_ROUTE", x=54, y=17, connection=0),
     dict(type="unit_action", unit_id=1060, action="MISSION_ESTABLISH_TRADE_ROUTE", x=54, y=17, connection=0)),
    ("buy_in_city", dict(city_id=1025, currency="faith", building_type=12),
     {"type": "city_purchase", "city_id": 1025, "yield": "faith", "building_type": 12}),
    ("buy_tile", dict(city_id=1025, x=52, y=17), dict(type="city_buy_tile", city_id=1025, x=52, y=17)),
    ("set_city_focus", dict(city_id=1025, focus="gold"), dict(type="city_focus", city_id=1025, action="gold")),
    ("city_attack", dict(city_id=1025, x=51, y=18), dict(type="city_ranged_attack", city_id=1025, x=51, y=18)),
    ("city_state_action", dict(player_id=22, action="gift_small"),
     dict(type="city_state_action", player_id=22, action="gift_small")),
]


@pytest.mark.parametrize("tool,args,sent", ORDERS, ids=[o[0] for o in ORDERS])
def test_order(tmp_path, tool, args, sent):
    async def scenario():
        async with playing(tmp_path) as (_, dll, client):
            await dll.connect()
            await settle()
            ok, text = await call(client, tool, **args)
            assert ok and text.startswith("Done."), text
            [message] = [m for m in dll.received if m["type"] == sent["type"]]
            assert {k: v for k, v in message.items() if k != "request_id"} == sent
            dll.replies[sent["type"]] = {
                "type": f"{sent['type']}_result", "success": False, "error": {"code": "NO", "message": "Not now"},
            }
            ok, text = await call(client, tool, **args)
            assert not ok and "NO: Not now" in text
    run(scenario())


def test_buying_needs_exactly_one_item(tmp_path):
    async def scenario():
        async with playing(tmp_path) as (_, dll, client):
            await dll.connect()
            await settle()
            for args in ({}, {"unit_type": 1, "building_type": 2}):
                ok, _ = await call(client, "buy_in_city", city_id=1025, currency="gold", **args)
                assert not ok
            assert "city_purchase" not in [m["type"] for m in dll.received]
    run(scenario())


def test_trade_offer_shows_both_sides_and_how_to_answer():
    text = views.event({
        "type": "diplomatic_message", "turn": 50, "player": 1, "player_name": "Polynesia", "message": "A deal?",
        "deal": {"items": [
            {"item_type": 0, "from_player": 1, "text": "30 gold"},
            {"item_type": 11, "from_player": 0, "text": "embassy"},
        ]},
    })
    assert "Polynesia (player 1) says: A deal?" in text
    assert "They give: 30 gold. You give: embassy." in text
    assert "answer_trade_offer(ai_player_id=1" in text


def test_leader_question_shows_the_answers_and_what_silence_means():
    text = views.event({
        "type": "diplomatic_message", "turn": 50, "player": 1, "player_name": "Polynesia", "message": "Stop digging.",
        "question_id": 7, "no_answer": "you promise nothing and refuse nothing",
        "answers": [{"answer": 1, "text": "No."}, {"answer": 2, "text": "We will stop.", "note": "A promise."}],
    })
    assert "answer_leader(question_id=7, answer=...)" in text
    assert "1. No.\n" in text and "2. We will stop. (A promise.)" in text
    assert "until the end of turn 51. No answer: you promise nothing and refuse nothing." in text


def test_expired_request_says_what_that_did():
    text = views.event({
        "type": "diplomatic_expired", "turn": 52, "player": 1, "player_name": "Polynesia", "what": "request",
        "effect": "You did not answer, which counts as a refusal.",
    })
    assert text == "[turn 52] The request from Polynesia (player 1) has expired. You did not answer, which counts as a refusal."


def test_diplomacy_lists_the_topics_for_each_leader():
    assert "talk_to_leader topics: friendship, joint_war (about player 3 or 4)" in screens.diplomacy(replies.DIPLOMACY)


def test_demographics_do_not_show_what_is_only_for_the_log():
    hidden = ("revealed_tiles", "improved_tiles", "treasury", "gold_per_turn", "military_units", "military_resting",
              "workers", "workers_resting", "settlers")
    reply = {
        "active_player_id": 0, "map_tiles": 9871, "visible_enemies": 9872,
        "players": [{"player_id": i, "name": n, "civ": n, "is_human": i == 0, "team": i, "alive": True, "score": 10, "cities": 1,
                     "citizens": 3, "techs": 2, "science_per_turn": 9876 + i, **dict.fromkeys(hidden, 9870 + i), "stats": {"population": 5}} for i, n in ((0, "Rome"), (1, "China"))],
        "rankings": {"population": {"best": 5, "average": 5, "worst": 5}},
    }
    text = views.demographics(reply, 0)
    assert "population: 5" in text and "987" not in text and "science" not in text
    assert not any(key in text for key in (*hidden, "map_tiles", "visible_enemies"))
