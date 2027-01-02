"""The picture of the map: the right thing on the right tile, and the words on it."""

from __future__ import annotations

import base64
import io
import math

from PIL import Image, ImageColor

from game_server import map_image, views
from game_server.map_image import Scene, View
from game_server.tests.test_sight import scene as played

BORDERS = {"at_war": False, "their_borders_open_to_you": False}
FRIENDSHIP = {"at_war": False, "is_friend": False, "is_ally": False}


def ground(x: int, y: int, terrain: int = 0, **more) -> dict:
    return {"x": x, "y": y, "terrain_type": terrain, "feature_type": -1, "is_hills": False, "is_mountain": False,
            "is_visible": True, "is_water": terrain in (5, 6), **more}


def scene(*tiles, units=(), cities=(), civs=(), states=(), width=66, wraps=True) -> Scene:
    return Scene(
        {"map_width": width, "map_height": 42, "map_wraps_x": wraps, "tiles": list(tiles)}, {"units": []}, {"cities": []},
        {"units": list(units), "cities": list(cities)}, {"civilizations": list(civs), "city_states": list(states)}, 0,
    )


def brute(**more) -> dict:
    return {"player_id": 63, "owner_name": "Barbarians", "at_war": True, "name": "Brute", "x": 10, "y": 10,
            "hit_points": 50, "max_hit_points": 100, "is_combat_unit": True, "strength": 8, "ranged_strength": 0, **more}


def picture(s: Scene, view: View) -> Image.Image:
    return Image.open(io.BytesIO(map_image.draw(s, view)[0])).convert("RGB")


def words(s: Scene, view: View, t: dict) -> list[str]:
    return [line.texts[0] for line in map_image._lines(s, view, t, map_image._things(s))]


def close(pixel, color: str) -> bool:
    return all(abs(a - b) < 12 for a, b in zip(pixel, ImageColor.getrgb(color)))


def test_neighbours_are_the_tiles_at_distance_one():
    for x, y in ((10, 10), (10, 11)):
        around = map_image._neighbours(x, y)
        assert len(set(around)) == 6
        assert all(views.hex_distance(x, y, *place) == 1 for place in around)


def test_north_is_up_and_odd_rows_stand_half_a_tile_to_the_right():
    image = picture(scene(ground(10, 11, 1), ground(10, 10, 2), ground(11, 10, 4), ground(10, 9, 5)), View(10, 10, 1))
    half = image.width / 5
    size = 2 * half / math.sqrt(3)
    for across, down, terrain in ((2, 0, 1), (1, 1, 2), (3, 1, 4), (2, 2, 5)):
        spot = image.getpixel((round(across * half), round(size * (0.4 + 1.5 * down))))  # above the words
        assert close(spot, map_image.TERRAIN_COLOR[terrain])


def test_the_picture_goes_on_across_the_date_line():
    tiles = ground(65, 10, 1), ground(0, 10, 2)
    assert [s[0] for s in map_image.tiles_of(scene(*tiles), View(0, 10, 1))] == [-1, 0]
    assert [s[0] for s in map_image.tiles_of(scene(*tiles, wraps=False), View(0, 10, 1))] == [0]


def test_every_picture_stays_in_the_size_limits():
    everywhere = [ground(x, y, yields={"food": 2}) for x in range(66) for y in range(42)]
    for radius in (4, 8, 99):
        image = picture(scene(*everywhere), View(30, 20, radius, map_image.FIELDS))
        # Claude's own limit: https://platform.claude.com/docs/en/build-with-claude/vision-coordinates
        assert max(image.size) <= map_image.MAX_WIDTH and math.ceil(image.width / 28) * math.ceil(image.height / 28) <= 4784
    small = scene(*(ground(x, y) for x in range(20) for y in range(20)), width=20)
    assert len(map_image.tiles_of(small, View(5, 10, 17))) == len(small.known), "each tile once"


FULL = ground(
    10, 10, 1, is_hills=True, feature_type=5, is_river=True, route_type=0, resource_name="Iron", resource_quantity=2,
    improvement_name="Mine", yields={"food": 1, "production": 3}, owner_id=0, owner_name="France", is_visible=False)


def test_a_tile_says_it_all_as_keys_and_values():
    s = scene(FULL, units=[brute()])
    assert words(s, View(10, 10, fields=map_image.FIELDS), FULL) == [
        "10,10", "fog: yes", "owner: France", "unit: Barbarian Brute", "HP 50, strength 8", "resource: 2 Iron", "improvement: Mine",
        "route: road", "terrain: plains hills", "feature: forest", "river: yes", "yields: 1F 3P"]
    assert words(s, View(10, 10, fields=("resource", "yields")), FULL) == [
        "10,10", "fog: yes", "resource: 2 Iron", "yields: 1F 3P"]
    assert words(s, View(10, 10), FULL) == [
        "10,10", "fog: yes", "owner: France", "unit: Barbarian Brute", "improvement: Mine", "route: road",
        "terrain: plains hills", "feature: forest", "river: yes"], "the default: no resource, yields or unit details"
    assert words(s, View(10, 10, 9), FULL) == ["10,10", "fog: yes", "owner: France", "unit: Barbarian Brute"]


def test_units_are_named_by_their_civilization():
    assert [map_image.adjective(name) for name in ("Rome", "The Aztecs", "St. Petersburg")] == ["Roman", "Aztec", "St. Petersburg"]
    s = scene(ground(10, 10), units=[brute(player_id=5, owner_name="Rome", name="Archer", ranged_strength=7)])
    s.empire = "Russian Empire"
    mine = {"id": 1, "unit_type_name": "Warrior", "x": 10, "y": 10, "max_hit_points": 100, "damage": 22, "is_combat_unit": True,
            "moves_remaining": 60, "max_moves": 120, "level": 2, "promotion_ready": True}
    s.units["units"].append(mine)
    assert [line.texts[0] for line in map_image._things(s)[10, 10]] == [
        "unit: Russian Warrior", "HP 78, moves 1/2, level 2, can be promoted",
        "unit: Roman Archer", "HP 50, strength 8, ranged 7"]
    assert "(10,10) distance 0: Roman Archer (player 5), at war with you\n" in map_image.caption(s, View(10, 10), []) + "\n"
    detailed = map_image.caption(s, View(10, 10, fields=("unit", "unit_stats")), [])
    assert "Roman Archer (player 5), at war with you, HP 50, strength 8" in detailed and "(unit 1), HP 78" in detailed
    assert "The Russian units, cities and land are yours." in map_image.caption(s, View(10, 10), [])


def test_a_tile_without_room_says_so():
    tiles = [{**FULL, "x": x, "y": y} for x in range(40) for y in range(40)]
    _, left_out = map_image.draw(scene(*tiles), View(20, 20, 17, map_image.FIELDS))
    assert "yields" in left_out and "owner" not in left_out
    kept, dropped = map_image._squeeze(map_image._lines(scene(FULL), View(10, 10, fields=map_image.FIELDS), FULL, {}), 9, 80)
    assert kept[-1].texts == ("...",) and kept[0].texts[0] == "10,10" and "yields" in dropped
    assert "Some tiles had no room for: yields." in map_image.caption(scene(FULL), View(10, 10), ["yields"])
    assert map_image.draw(scene(FULL), View(10, 10))[1] == []


def test_land_of_others_says_what_it_means_to_enter():
    def said(**who):
        t = ground(10, 10, owner_id=5, owner_name="Cahokia")
        return words(scene(t, **who), View(10, 10), t)[1:3]
    assert said(states=[{"player_id": 5, **FRIENDSHIP}]) == ["owner: Cahokia", "entry: trespass"]
    assert said(states=[{"player_id": 5, **FRIENDSHIP, "is_friend": True}]) == ["owner: Cahokia", "entry: open"]
    assert said(civs=[{"player_id": 5, **BORDERS}]) == ["owner: Cahokia", "entry: closed"]
    assert said(civs=[{"player_id": 5, **BORDERS, "their_borders_open_to_you": True}]) == ["owner: Cahokia", "entry: open"]
    assert said(civs=[{"player_id": 5, **BORDERS, "at_war": True}]) == ["owner: Cahokia", "entry: at war"]


def test_fog_can_be_left_out():
    s = scene(ground(10, 10), ground(11, 10, is_visible=False))
    assert len(map_image.tiles_of(s, View(10, 10))) == 2
    assert len(map_image.tiles_of(s, View(10, 10, fog=False))) == 1


def test_find_writes_out_only_what_was_looked_for():
    iron = ground(10, 10, resource_name="Iron", yields={"food": 1})
    wheat = ground(11, 10, resource_name="Wheat")
    s = scene(iron, wheat)
    assert words(s, View(10, 10, fields=("owner",), find="Iron"), iron) == ["10,10", "resource: Iron"]
    assert words(s, View(10, 10, find="iron"), wheat) == ["11,10"]
    assert words(s, View(10, 10, find="resource"), iron) == ["10,10"], "it looks at values, not at keys"
    assert "(10,10) distance 0: resource: Iron" in map_image.caption(s, View(10, 10, fields=("owner",), find="iron"), [])
    missing = map_image.caption(s, View(10, 10, find="oil"), [])
    assert 'No tile here has "oil" in a field.' in missing and "Resources here: Iron, Wheat." in missing


def test_enemies_are_red_and_others_purple():
    for at_war, color in ((True, map_image.ENEMY), (False, map_image.OTHER)):
        image = picture(scene(ground(10, 10), units=[brute(at_war=at_war)]), View(10, 10, 0))
        assert sum(n for n, pixel in image.getcolors(1 << 16) if close(pixel, color)) > 200


def test_every_field_can_give_the_colour():
    s = scene({**FULL, "is_visible": True}, ground(11, 10, resource_name="Wheat"), units=[brute()],
              cities=[{**brute(x=11), "name": "Cahokia", "is_city_state": True}])
    iron, wheat = s.tiles["tiles"]
    for field in map_image.FIELDS:
        fill = map_image._filler(s, field)
        assert fill(iron) != fill(wheat), field
    assert map_image._filler(s, "owner")(iron) == map_image.YOUR_LAND
    assert map_image._filler(s, "unit")(iron) == map_image._filler(s, "city")(wheat) == map_image.ENEMY_LAND


def test_nothing_revealed_is_a_black_picture():
    assert len(picture(scene(), View(10, 10)).getcolors()) == 1


def test_the_tool_returns_the_ids_and_the_picture(tmp_path):
    async def play(game, dll, client):
        result = await client.call_tool("get_map_image", {"x": 50, "y": 17, "radius": 2})
        text, image = result.content
        assert "(50,17) distance 0: French city Paris (city 1025), size 2" in text.text
        assert "(50,18) distance 1: French Scout (unit 1049)" in text.text.splitlines(), "no details unless asked"
        assert image.type == "image" and image.mime_type == "image/png"
        assert Image.open(io.BytesIO(base64.b64decode(image.data))).width > 500
        chosen = {"x": 50, "y": 17, "fields": ["yields"], "color_by": "yields", "find": "food", "fog": False}
        assert not (await client.call_tool("get_map_image", chosen)).is_error
        assert (await client.call_tool("get_map_image", {**chosen, "color_by": "mood"})).is_error
    played(tmp_path, play)
