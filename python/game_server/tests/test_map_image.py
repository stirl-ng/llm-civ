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
            "hit_points": 50, "max_hit_points": 100, "is_combat_unit": True, **more}


def picture(s: Scene, view: View, color_by="owner") -> Image.Image:
    return Image.open(io.BytesIO(map_image.draw(s, view, color_by))).convert("RGB")


def words(s: Scene, view: View, t: dict, most: int = 9) -> list[str]:
    there = map_image._things(s).get((t["x"], t["y"]), [])
    return [texts[0] for texts, _ in map_image._lines(s, view, t, there, most)]


def close(pixel, color: str) -> bool:
    return all(abs(a - b) < 12 for a, b in zip(pixel, ImageColor.getrgb(color)))


def test_neighbours_are_the_tiles_at_distance_one():
    for x, y in ((10, 10), (10, 11)):
        around = map_image._neighbours(x, y)
        assert len(set(around)) == 6
        assert all(views.hex_distance(x, y, *place) == 1 for place in around)


def test_north_is_up_and_odd_rows_stand_half_a_tile_to_the_right():
    image = picture(scene(ground(10, 11, 1), ground(10, 10, 2), ground(11, 10, 4), ground(10, 9, 5)), View(10, 10, 1), "terrain")
    half, size = map_image.LARGEST_HEX / 2, map_image.LARGEST_HEX / math.sqrt(3)
    for across, down, terrain in ((2, 0, 1), (1, 1, 2), (3, 1, 4), (2, 2, 5)):
        spot = image.getpixel((round((across - 0.75) * half), round(size * (1 + 1.5 * down))))  # beside the words
        assert close(spot, map_image.TERRAIN_COLOR[terrain])


def test_the_picture_goes_on_across_the_date_line():
    tiles = ground(65, 10, 1), ground(0, 10, 2)
    assert picture(scene(*tiles), View(0, 10, 1)).width == 2.5 * map_image.LARGEST_HEX
    assert picture(scene(*tiles, wraps=False), View(0, 10, 1)).width == 1.5 * map_image.LARGEST_HEX


def test_every_picture_stays_in_the_size_limits():
    everywhere = [ground(x, y) for x in range(66) for y in range(42)]
    for radius in (4, 8, 12, 99):
        image = picture(scene(*everywhere), View(30, 20, radius))
        # Claude's own limit: https://platform.claude.com/docs/en/build-with-claude/vision-coordinates
        assert max(image.size) <= map_image.MAX_WIDTH and math.ceil(image.width / 28) * math.ceil(image.height / 28) <= 4784
    small = scene(*(ground(x, y) for x in range(20) for y in range(20)), width=20)
    assert len(map_image.tiles_of(small, View(5, 10, 17))) == len(small.known), "each tile once"


def test_a_tile_says_it_all_in_words():
    t = ground(10, 10, 1, is_hills=True, feature_type=5, is_river=True, route_type=0, resource_name="Iron", resource_quantity=2,
               improvement_name="Mine", yields={"food": 1, "production": 3}, owner_id=0, owner_name="France", is_visible=False)
    assert words(scene(t, units=[brute()]), View(10, 10), t) == [
        "10,10 fog", "enemy Brute 50%", "yours", "plains hills Forest".lower(), "river, road", "2 Iron [Mine]", "1 food 3 prod"]
    assert words(scene(t, units=[brute()]), View(10, 10), t, most=3) == ["10,10 fog", "enemy Brute 50%", "yours"]


def test_land_of_others_says_what_it_means_to_enter():
    def said(**who):
        t = ground(10, 10, owner_id=5, owner_name="Cahokia")
        return words(scene(t, **who), View(10, 10), t)[1]
    assert said(states=[{"player_id": 5, **FRIENDSHIP}]) == "Cahokia: trespass"
    assert said(states=[{"player_id": 5, **FRIENDSHIP, "is_friend": True}]) == "Cahokia: open"
    assert said(civs=[{"player_id": 5, **BORDERS}]) == "Cahokia: closed"
    assert said(civs=[{"player_id": 5, **BORDERS, "their_borders_open_to_you": True}]) == "Cahokia: open"
    assert said(civs=[{"player_id": 5, **BORDERS, "at_war": True}]) == "Cahokia: at war"


def test_fog_can_be_left_out():
    s = scene(ground(10, 10), ground(11, 10, is_visible=False))
    assert len(map_image.tiles_of(s, View(10, 10))) == 2
    assert len(map_image.tiles_of(s, View(10, 10, fog=False))) == 1


def test_show_names_only_one_kind_of_thing():
    iron = ground(10, 10, resource_name="Iron", yields={"food": 1})
    s = scene(iron, ground(11, 10, resource_name="Wheat"), units=[brute()])
    assert words(s, View(10, 10, show="Iron"), iron) == ["10,10", "Iron"]
    assert words(s, View(10, 10, show="units"), iron) == ["10,10", "enemy Brute 50%"]
    assert "(10,10) distance 0: Iron, land of nobody" in map_image.caption(s, View(10, 10, show="iron"), {})
    missing = map_image.caption(s, View(10, 10, show="oil"), {})
    assert "Nothing here for show=oil." in missing and "Resources here: Iron, Wheat." in missing


def test_enemies_are_red_and_others_purple():
    for at_war, color in ((True, map_image.ENEMY), (False, map_image.OTHER)):
        image = picture(scene(ground(10, 10), units=[brute(at_war=at_war)]), View(10, 10, 0))
        assert sum(n for n, pixel in image.getcolors(1 << 16) if close(pixel, color)) > 200


def test_nothing_revealed_is_a_black_picture():
    assert len(picture(scene(), View(10, 10)).getcolors()) == 1


def test_the_tool_returns_the_ids_and_the_picture(tmp_path):
    async def play(game, dll, client):
        result = await client.call_tool("get_map_image", {"x": 50, "y": 17, "radius": 2})
        text, image = result.content
        assert "(50,17) distance 0: your city Paris (city 1025), size 2" in text.text
        assert "(50,18) distance 1: your Scout (unit 1049), level 1" in text.text
        assert image.type == "image" and image.mime_type == "image/png"
        assert Image.open(io.BytesIO(base64.b64decode(image.data))).size == (704, 591)
    played(tmp_path, play)
