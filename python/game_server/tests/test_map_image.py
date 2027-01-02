"""The picture of the map: the right thing on the right tile."""

from __future__ import annotations

import base64
import io

from PIL import Image, ImageColor

from game_server import map_image, views
from game_server.tests.test_sight import scene

EMPTY = {"map_width": 66, "map_wraps_x": True, "units": [], "cities": []}


def ground(x: int, y: int, terrain: int = 0, **more) -> dict:
    return {"x": x, "y": y, "terrain_type": terrain, "feature_type": -1, "is_hills": False, "is_mountain": False,
            "is_visible": True, "is_water": terrain in (5, 6), **more}


def picture(tiles: list[dict], x: int, y: int, radius: int, foreign=EMPTY, width: int = 66, wraps: bool = True) -> Image.Image:
    reply = {"map_width": width, "map_height": 42, "map_wraps_x": wraps, "tiles": tiles}
    nothing = {"units": [], "cities": []}
    return Image.open(io.BytesIO(map_image.draw(reply, nothing, nothing, foreign, x, y, radius, 0))).convert("RGB")


def close(pixel, color: str) -> bool:
    return all(abs(a - b) < 12 for a, b in zip(pixel, ImageColor.getrgb(color)))


def test_neighbours_are_the_tiles_at_distance_one():
    for x, y in ((10, 10), (10, 11)):
        around = map_image._neighbours(x, y)
        assert len(set(around)) == 6
        assert all(views.hex_distance(x, y, *place) == 1 for place in around)


def test_north_is_up_and_odd_rows_stand_half_a_tile_to_the_right():
    image = picture([ground(10, 11, 1), ground(10, 10, 2), ground(11, 10, 4), ground(10, 9, 5)], 10, 10, 1)
    half, row = map_image.NEAR_HEX / 2, map_image.NEAR_HEX / 3 ** 0.5 * 1.5
    top = map_image.NEAR_HEX / 3 ** 0.5
    for across, down, terrain in ((2, 0, 1), (1, 1, 2), (3, 1, 4), (2, 2, 5)):
        assert close(image.getpixel((round(across * half), round(top + down * row))), map_image.TERRAIN_COLOR[terrain])


def test_the_picture_goes_on_across_the_date_line():
    tiles = [ground(65, 10, 1), ground(0, 10, 2)]
    assert picture(tiles, 0, 10, 1).width == round(2.5 * map_image.NEAR_HEX)
    assert picture(tiles, 0, 10, 1, wraps=False).width == round(1.5 * map_image.NEAR_HEX)


def test_a_wide_view_of_a_small_map_shows_each_tile_once_and_stays_in_the_size_limit():
    image = picture([ground(x, y) for x in range(40) for y in range(24)], 5, 12, map_image.MAX_RADIUS, width=40)
    assert image.width == round(40.5 * map_image.FAR_HEX) + 48
    big = picture([ground(x, y) for x in range(66) for y in range(42)], 30, 20, map_image.MAX_RADIUS)
    # Claude's own limit: https://platform.claude.com/docs/en/build-with-claude/vision-coordinates
    assert max(big.size) <= 2000 and -(-big.width // 28) * -(-big.height // 28) <= 4784


def test_enemies_are_red_and_others_purple():
    def brute(at_war):
        unit = {"player_id": 63, "owner_name": "Barbarians", "at_war": at_war, "name": "Brute", "x": 10, "y": 10,
                "hit_points": 50, "max_hit_points": 100, "is_combat_unit": True}
        image = picture([ground(10, 10)], 10, 10, 0, {**EMPTY, "units": [unit]})
        return image.getcolors(1 << 16)
    for at_war, color in ((True, map_image.ENEMY), (False, map_image.OTHER)):
        assert sum(n for n, pixel in brute(at_war) if close(pixel, color)) > 200


def test_nothing_revealed_is_a_black_picture():
    assert picture([], 10, 10, 2).getcolors() is not None


def test_the_tool_returns_the_ids_and_the_picture(tmp_path):
    async def play(game, dll, client):
        result = await client.call_tool("get_map_image", {"x": 50, "y": 17, "radius": 2})
        text, image = result.content
        assert text.text.splitlines()[0] == "(50,17) distance 0: your city Paris (city 1025)"
        assert "(50,18) distance 1: your Scout (unit 1049)" in text.text
        assert image.type == "image" and image.mime_type == "image/png"
        assert Image.open(io.BytesIO(base64.b64decode(image.data))).size == (528, 443)
    scene(tmp_path, play)
