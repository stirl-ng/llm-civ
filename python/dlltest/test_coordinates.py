"""The DLL, the game and our Python code mean the same tile by (x, y) (STI-10).

Works on any loaded game, so that it can run on several map sizes and types:

    python -m pytest dlltest/test_coordinates.py --any-game -v

Run it once on a small map and once on a large one, and once on a map type
with edges if possible. Each run prints the size and whether the map wraps.
"""

from __future__ import annotations

import pytest

from game_server.views import hex_distance, wrap_width

pytestmark = pytest.mark.smoke

MAX_WORK_RANGE = 5  # the farthest that the mod lets a city work


@pytest.fixture(scope="module")
def world(call) -> dict:
    response = call("get_visible_tiles", "visible_tiles_result")
    print(f"\nmap {response['map_width']}x{response['map_height']}, wraps: {response['map_wraps_x']}")
    return response


@pytest.fixture(scope="module")
def units(call) -> list[dict]:
    return call("get_units", "units_result")["units"]


def reachable(call, unit: dict) -> list[dict]:
    return call("get_reachable_tiles", "reachable_tiles_result", unit_id=unit["id"])["tiles"]


def test_tiles_are_on_the_map_and_listed_once(world):
    tiles = [(t["x"], t["y"]) for t in world["tiles"]]
    assert len(tiles) == len(set(tiles))
    assert all(0 <= x < world["map_width"] and 0 <= y < world["map_height"] for x, y in tiles)


def test_our_units_stand_on_visible_tiles(world, units):
    visible = {(t["x"], t["y"]) for t in world["tiles"] if t["is_visible"]}
    for unit in units:
        assert (unit["x"], unit["y"]) in visible, unit


def test_reachable_tiles_connect_by_our_neighbors(call, world, units):
    """Wrong rows or a wrong shift of odd rows would leave gaps between the tiles of a walk."""
    width = wrap_width(world)
    ours = {(u["x"], u["y"]) for u in units}  # can be walked through without being a place to stop
    for unit in units:
        start = (unit["x"], unit["y"])
        left = {(t["x"], t["y"]) for t in reachable(call, unit)} - {start}
        between = ours - {start}
        edge = [start]
        while edge:
            here = edge.pop()
            near = {t for t in left if hex_distance(*here, *t, width) == 1}
            passed = {t for t in between if hex_distance(*here, *t, width) == 1}
            left -= near
            between -= passed
            edge += near | passed
        assert not left, f"unit {unit['id']} at {start} reaches {sorted(left)}, which no step leads to"


def test_worked_tiles_are_near_their_city(call, world):
    for city in call("get_cities", "cities_result")["cities"]:
        for tile in call("get_city", "get_city_result", city_id=city["id"])["worked_tiles"]:
            distance = hex_distance(city["x"], city["y"], tile["x"], tile["y"], wrap_width(world))
            assert distance <= MAX_WORK_RANGE, f"{city['name']} works {tile}, {distance} tiles away"


@pytest.mark.parametrize("dx,dy", [(1, 0), (0, 1)], ids=["x", "y"])
def test_position_off_the_map_is_rejected(dll, call, world, units, dx, dy):
    """The engine wraps x around, which sent the unit to another tile without an error."""
    unit = units[0]
    for x, y in ((world["map_width"] * dx, world["map_height"] * dy), (-dx, -dy)):
        for message in (
            {"type": "move_unit", "unit_id": unit["id"], "to": [x, y]},
            {"type": "unit_ranged_attack", "unit_id": unit["id"], "target": [x, y]},
            {"type": "unit_action", "unit_id": unit["id"], "action": "MISSION_ROUTE_TO", "x": x, "y": y},
        ):
            response = dll.request(message)
            assert (response["type"], response.get("code")) == ("error", "INVALID_ARGUMENT"), response


def test_a_unit_arrives_where_it_was_sent(call):
    """Last, because it changes the game."""
    for unit in call("get_units", "units_result")["units"]:
        here = (unit["x"], unit["y"])
        for tile in reachable(call, unit):
            there = (tile["x"], tile["y"])
            # Off a straight row, so that a mix-up of x and y or of the rows shows.
            if there[1] != here[1] and tile["can_enter"] and not tile["can_attack"]:
                call("move_unit", "move_unit_result", unit_id=unit["id"], to=list(there))
                after = next(u for u in call("get_units", "units_result")["units"] if u["id"] == unit["id"])
                assert (after["x"], after["y"]) == there
                return
    pytest.skip("no unit can move to another row this turn")
