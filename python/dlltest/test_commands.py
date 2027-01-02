"""Per-command smoke tests: each command answers, with the right type and keys."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.smoke

CONTROL_ENDTURN = 13  # ControlTypes in CvEnums.h

UNIT_KEYS = {
    "id", "x", "y", "unit_type", "unit_type_name", "moves_remaining", "max_moves",
    "damage", "experience", "level", "promotion_ready", "activity",
}


def require_keys(obj: dict, keys: set[str], where: str) -> None:
    missing = keys - obj.keys()
    assert not missing, f"{where} is missing {sorted(missing)}: {obj}"


@pytest.fixture(scope="module")
def units(call) -> list[dict]:
    return call("get_units", "units_result")["units"]


# --- Reads --------------------------------------------------------------


def test_ping(call):
    call("ping", "pong")


def test_get_state(call, game):
    state = call("get_state", "state_refresh")["state"]
    assert state["turn"] == game.turn
    assert state["activePlayer"] == game.player_id


def test_get_units(units):
    assert units, "the active player has no units"
    for unit in units:
        require_keys(unit, UNIT_KEYS, f"unit {unit.get('id')}")


def test_get_cities(call, game):
    response = call("get_cities", "cities_result")
    assert response["player_id"] == game.player_id
    assert isinstance(response["cities"], list)


def test_get_player_status(call, game):
    response = call("get_player_status", "player_status_result")
    assert response["turn"] == game.turn
    require_keys(response, {"gold", "science", "culture", "faith", "happiness", "golden_age"}, "player status")


def test_get_turn_blockers(call):
    blockers = call("get_turn_blockers", "turn_blockers_result")["blockers"]
    for blocker in blockers:
        require_keys(blocker, {"type", "type_id"}, "turn blocker")


def test_get_decisions(call):
    for decision in call("get_decisions", "decisions_result")["decisions"]:
        require_keys(decision, {"kind", "options"}, "decision")


def test_choose_decision_that_is_not_open(dll):
    response = dll.request({"type": "choose_decision", "kind": "ideology", "option": "0"})
    assert response["success"] is False
    assert response["error"]["code"] == "CANNOT_CHOOSE"


def test_get_available_techs(call):
    response = call("get_available_techs", "available_techs_result")
    require_keys(response, {"current_research", "available_techs"}, "available techs")


def test_get_available_policies(call):
    response = call("get_available_policies", "available_policies_result")
    require_keys(
        response,
        {"next_policy_cost", "unlockable_branches", "unlocked_branches", "adoptable_policies", "adopted_policies"},
        "available policies",
    )


def test_get_demographics(call, game):
    players = call("get_demographics", "demographics_result")["players"]
    assert any(p["player_id"] == game.player_id for p in players), "active player missing from demographics"
    for player in players:
        require_keys(player, {"player_id", "name", "civ", "stats"}, f"demographics player {player.get('player_id')}")


def test_get_notifications(call):
    response = call("get_notifications", "notifications_result")
    assert response["count"] == len(response["notifications"])


def test_get_visible_tiles(call):
    response = call("get_visible_tiles", "visible_tiles_result")
    width, height = response["map_width"], response["map_height"]
    assert response["tiles"], "no visible tiles"
    for tile in response["tiles"]:
        assert 0 <= tile["x"] < width and 0 <= tile["y"] < height, f"tile off the map: {tile}"


def test_can_do_control(call):
    response = call("can_do_control", "can_do_control_result", control_type=CONTROL_ENDTURN)
    assert response["control_type"] == CONTROL_ENDTURN


def test_get_unit_promotions(call, units):
    for unit in units:
        response = call("get_unit_promotions", "get_unit_promotions_result", unit_id=unit["id"])
        assert [u["unit_id"] for u in response["units"]] == [unit["id"]]


def test_get_reachable_tiles(call, units):
    for unit in units:
        response = call("get_reachable_tiles", "reachable_tiles_result", unit_id=unit["id"])
        here = {"x": unit["x"], "y": unit["y"]}
        assert response["unit_position"] == here
        assert any(t["x"] == here["x"] and t["y"] == here["y"] for t in response["tiles"]), (
            f"unit {unit['id']}'s own tile is not reachable"
        )


def test_get_unit_build_options(call, units):
    for unit in units:
        response = call("get_unit_build_options", "unit_build_options_result", unit_id=unit["id"])
        assert response["unit_id"] == unit["id"]
        assert isinstance(response["tiles"], list)


def test_get_city_production(call, game):
    cities = call("get_cities", "cities_result")["cities"]
    if not cities:
        pytest.skip(f"save '{game.save}' has no cities")
    for city in cities:
        response = call("get_city_production", "city_production_result", city_id=city["id"])
        for item in response["trainable_units"]:
            assert item["cost"] > 0 and item["moves"] > 0, item
        for item in response["constructable_buildings"]:
            assert item["cost"] > 0 and isinstance(item["maintenance"], int), item


def test_own_units_show_their_strength(units):
    for unit in units:
        assert unit["is_combat_unit"] == (unit.get("strength", 0) > 0 or unit.get("ranged_strength", 0) > 0), unit


def test_open_branches_are_not_offered_again(call):
    response = call("get_available_policies", "available_policies_result")
    branches = {b["id"] for b in response["unlocked_branches"]}
    assert not branches & {b["id"] for b in response["unlockable_branches"]}


# --- Screens (PipeViews.cpp) ------------------------------------------------


def test_visible_tiles_have_yields(call):
    tiles = call("get_visible_tiles", "visible_tiles_result")["tiles"]
    assert all("yields" in t for t in tiles)
    assert any(t["yields"].get("food") for t in tiles), "no tile has food"


def test_foreign_presence_has_no_unit_of_ours(call, game):
    response = call("get_foreign_presence", "get_foreign_presence_result")
    tiles = {(t["x"], t["y"]): t for t in call("get_visible_tiles", "visible_tiles_result")["tiles"]}
    for unit in response["units"]:
        assert unit["player_id"] != game.player_id
        assert tiles[unit["x"], unit["y"]]["is_visible"], f"a unit in fog is shown: {unit}"
    for city in response["cities"]:
        assert city["player_id"] != game.player_id
        assert (city["x"], city["y"]) in tiles, f"a city on an unexplored tile is shown: {city}"


def test_get_unit_actions(call, units):
    for unit in units:
        response = call("get_unit_actions", "get_unit_actions_result", unit_id=unit["id"])
        assert response["unit_id"] == unit["id"]
        names = [a["action"] for a in response["actions"]]
        assert names and len(names) == len(set(names)), f"no actions, or two with the same id: {names}"


def test_blocked_upgrade_says_why(call, units):
    replies = [call("get_unit_actions", "get_unit_actions_result", unit_id=u["id"]) for u in units]
    blocked = [r for r in replies if "upgrade_blocked" in r]
    if not blocked:
        pytest.skip("no unit with a blocked upgrade in this save")
    for reply in blocked:
        assert reply["upgrade_to"] and reply["upgrade_cost"] > 0 and reply["upgrade_blocked"], reply
        assert "COMMAND_UPGRADE" not in [a["action"] for a in reply["actions"]], reply
        refusal = call("unit_action", "unit_action_result", unit_id=reply["unit_id"], action="COMMAND_UPGRADE")
        assert refusal["success"] is False and refusal["error"]["message"] == reply["upgrade_blocked"], refusal


def test_get_settle_sites(call):
    response = call("get_settle_sites", "get_settle_sites_result", limit=3)
    values = [s["value"] for s in response["sites"]]
    assert len(values) == min(3, response["total"])
    assert values == sorted(values, reverse=True)


def test_get_city(call):
    for city in call("get_cities", "cities_result")["cities"]:
        response = call("get_city", "get_city_result", city_id=city["id"])
        assert (response["x"], response["y"], response["population"]) == (city["x"], city["y"], city["population"])
        # Each citizen works a tile or is a specialist, and the city tile is always worked.
        assert len(response["worked_tiles"]) <= city["population"] + 1
        assert (city["x"], city["y"]) in {(t["x"], t["y"]) for t in response["worked_tiles"]}


def test_get_diplomacy(call, game):
    response = call("get_diplomacy", "get_diplomacy_result")
    assert game.player_id not in {c["player_id"] for c in response["civilizations"]}


def test_get_resources(call):
    for resource in call("get_resources", "get_resources_result")["resources"]:
        assert resource["usage"] in ("strategic", "luxury")


def test_get_victory_progress(call):
    assert call("get_victory_progress", "get_victory_progress_result")["victories"]


def test_tech_tree_agrees_with_available_techs(call):
    techs = call("get_tech_tree", "get_tech_tree_result")["techs"]
    available = call("get_available_techs", "available_techs_result")["available_techs"]
    assert {t["tech_id"] for t in techs if t["can_research"]} == {t["id"] for t in available}
    assert any(t["unlocks"] for t in techs)


REFUSED_ORDERS = [
    ("unit_action", {"unit_id": 999999, "action": "MISSION_SKIP"}, "UNIT_NOT_FOUND"),
    ("unit_action", {"unit_id": "first", "action": "NO_SUCH_ACTION"}, "CANNOT_DO_ACTION"),
    ("get_unit_actions", {"unit_id": 999999}, "UNIT_NOT_FOUND"),
    ("get_city", {"city_id": 999999}, "INVALID_CITY"),
    ("city_purchase", {"city_id": 999999, "yield": "gold", "unit_type": 0}, "INVALID_CITY"),
    ("city_purchase", {"city_id": "first", "yield": "wood", "unit_type": 0}, "INVALID_ARGUMENT"),
    ("city_purchase", {"city_id": "first", "yield": "gold", "unit_type": 99999}, "INVALID_ARGUMENT"),
    ("city_buy_tile", {"city_id": "first", "x": 0, "y": 0}, "CANNOT_PURCHASE"),
    ("city_focus", {"city_id": "first", "action": "no_such_focus"}, "INVALID_ARGUMENT"),
    ("city_ranged_attack", {"city_id": "first", "x": 0, "y": 0}, "CANNOT_ATTACK"),
    ("city_state_action", {"player_id": 0, "action": "gift_small"}, "INVALID_PLAYER_ID"),
]


@pytest.mark.parametrize("command,args,code", REFUSED_ORDERS, ids=[f"{c}-{code}" for c, _, code in REFUSED_ORDERS])
def test_order_is_refused(call, units, command, args, code):
    args = dict(args)
    if args.get("unit_id") == "first":
        args["unit_id"] = units[0]["id"]
    if args.get("city_id") == "first":
        args["city_id"] = call("get_cities", "cities_result")["cities"][0]["id"]
    response = call(command, f"{command}_result", **args)
    assert response["success"] is False, response
    assert response["error"]["code"] == code, response


# --- Bad input (STI-20) ---------------------------------------------------
# Each bad command must get an error reply carrying its request_id (the
# transport only returns a reply that matches it), and the DLL must still
# answer a ping afterwards. Before STI-20 several of these crashed the game.

BAD_INPUT = [
    ("unknown command", {"type": "no_such_command"}, "UNKNOWN_MESSAGE_TYPE"),
    ("player_id too large", {"type": "get_units", "player_id": 999}, "INVALID_PLAYER_ID"),
    ("player_id below -1", {"type": "get_units", "player_id": -5}, "INVALID_PLAYER_ID"),
    ("notifications player_id", {"type": "get_notifications", "player_id": 999}, "INVALID_PLAYER_ID"),
    ("status player_id", {"type": "get_player_status", "player_id": 999}, "INVALID_PLAYER_ID"),
    ("cities player_id", {"type": "get_cities", "player_id": 999}, "INVALID_PLAYER_ID"),
    ("techs player_id", {"type": "get_available_techs", "player_id": 999}, "INVALID_PLAYER_ID"),
    ("city-state player_id", {"type": "city_state_action", "player_id": 999, "action": "gift_small"}, "INVALID_PLAYER_ID"),
    ("ai_player_id", {"type": "trade_respond", "ai_player_id": 999, "accept": False}, "INVALID_PLAYER_ID"),
    ("tech_id", {"type": "choose_tech", "tech_id": 99999}, "INVALID_ARGUMENT"),
    ("policy_id", {"type": "adopt_policy", "policy_id": 99999}, "INVALID_ARGUMENT"),
    ("branch_id", {"type": "adopt_policy", "branch_id": 99999}, "INVALID_ARGUMENT"),
    ("belief_id", {"type": "select_pantheon", "belief_id": 99999}, "INVALID_ARGUMENT"),
    ("control_type", {"type": "do_control", "control_type": 9999}, "INVALID_ARGUMENT"),
    ("promotion_id", {"type": "promote_unit", "unit_id": 1002, "promotion_id": 99999}, "INVALID_ARGUMENT"),
]


@pytest.mark.parametrize("message,code", [(m, c) for _, m, c in BAD_INPUT], ids=[n for n, _, _ in BAD_INPUT])
def test_bad_input_is_rejected(dll, message, code):
    response = dll.request(dict(message))
    assert response.get("type") == "error", f"expected an error reply, got {response}"
    assert response.get("code") == code, f"expected {code}, got {response}"
    assert dll.request({"type": "ping"}).get("type") == "pong", "DLL stopped answering"


def test_production_item_out_of_range(dll):
    response = dll.request({"type": "set_city_production", "city_id": 1, "order_type": 0, "item_id": 99999})
    assert response.get("type") == "set_city_production_result", response
    assert response["error"]["code"] == "INVALID_ITEM", response
    assert dll.request({"type": "ping"}).get("type") == "pong", "DLL stopped answering"
