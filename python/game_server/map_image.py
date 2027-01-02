"""Draws the map as a picture, from the DLL's replies. It never touches the game's screen.

Like the other views it shows what the player can see and states facts (D9). The same facts as text are in
views.map_region.
"""

from __future__ import annotations

import io
import math
from typing import Callable, Optional

from PIL import Image, ImageDraw, ImageFont

from .views import FEATURE, Message, clean, hex_distance, wrap_width

# Claude counts an image in patches of 28 x 28 pixels, GPT in 32 x 32, so the size is the price.
NEAR_HEX = 96  # pixels across one tile, with names, resources and coordinates on it
FAR_HEX = 48  # only symbols fit, and the coordinates stand at the edges
NEAR_RADIUS = 5  # the widest view that is drawn with NEAR_HEX
MAX_RADIUS = 20
MAX_COLUMNS = 40  # Claude Code and Pi shrink a picture wider than 2000 pixels, and that blurs the labels
SMOOTH = 2  # drawn this much larger, then reduced, for clean edges

TERRAIN_COLOR = {
    0: "#7fae55", 1: "#cdb866", 2: "#ecdca6", 3: "#a3a68c", 4: "#f2f5f7", 5: "#8fc6e0", 6: "#4a82b5", 7: "#77706b",
}
UNEXPLORED = "#26262b"
FOG = (38, 38, 43, 105)
INK = "#1b1b1f"
YOURS, ENEMY, OTHER = "#1746b0", "#c01f1f", "#7a3d9a"  # you, at war with you, everybody else

Point = tuple[float, float]


class _Canvas:
    def __init__(self, width: int, height: int):
        self.image = Image.new("RGB", (width * SMOOTH, height * SMOOTH), UNEXPLORED)
        self.draw = ImageDraw.Draw(self.image, "RGBA")

    def polygon(self, points: list[Point], fill) -> None:
        self.draw.polygon([(x * SMOOTH, y * SMOOTH) for x, y in points], fill=fill)

    def line(self, points: list[Point], fill, width: float) -> None:
        self.draw.line([(x * SMOOTH, y * SMOOTH) for x, y in points], fill=fill, width=round(width * SMOOTH), joint="curve")

    def circle(self, x: float, y: float, r: float, fill, outline=None) -> None:
        box = [(x - r) * SMOOTH, (y - r) * SMOOTH, (x + r) * SMOOTH, (y + r) * SMOOTH]
        self.draw.ellipse(box, fill=fill, outline=outline, width=SMOOTH)

    def box(self, x: float, y: float, w: float, h: float, fill, round_by: float = 0) -> None:
        box = [(x - w / 2) * SMOOTH, (y - h / 2) * SMOOTH, (x + w / 2) * SMOOTH, (y + h / 2) * SMOOTH]
        self.draw.rounded_rectangle(box, round_by * SMOOTH, fill=fill, outline="white", width=SMOOTH)

    def fit(self, text: str, size: float, width: float):
        """The text at this size, or smaller until it fits the width."""
        while True:
            font = ImageFont.load_default(size * SMOOTH)
            if font.getlength(text) <= width * SMOOTH or size <= 9:
                return font
            size -= 0.5

    def text(self, x: float, y: float, text: str, size: float, fill=INK, width: float = 1e9, halo: bool = False) -> None:
        self.draw.text(
            (x * SMOOTH, y * SMOOTH), text, font=self.fit(text, size, width), fill=fill, anchor="mm",
            stroke_width=SMOOTH if halo else 0, stroke_fill="white",
        )

    def label(self, x: float, y: float, text: str, size: float, fill, width: float, round_by: float) -> None:
        """White text in a coloured box."""
        font = self.fit(text, size, width - 8)
        self.box(x, y, min(width, font.getlength(text) / SMOOTH + 10), size + 5, fill, round_by)
        self.draw.text((x * SMOOTH, y * SMOOTH), text, font=font, fill="white", anchor="mm")

    def png(self) -> bytes:
        width, height = self.image.size
        small = self.image.resize((width // SMOOTH, height // SMOOTH), Image.Resampling.LANCZOS)
        out = io.BytesIO()
        # A harness sends every picture again with every request, so the file is small too: about 60 KB.
        small.quantize(255, kmeans=1).save(out, "PNG", optimize=True)
        return out.getvalue()


def _tree(c: _Canvas, x: float, y: float, s: float) -> None:
    c.polygon([(x, y - s), (x - 0.7 * s, y + 0.6 * s), (x + 0.7 * s, y + 0.6 * s)], "#1f6130")


def _palm(c: _Canvas, x: float, y: float, s: float) -> None:
    c.circle(x, y, 0.75 * s, "#0f8a3c", "#0a5424")


def _hill(c: _Canvas, x: float, y: float, s: float) -> None:
    c.polygon([(x + 1.1 * s * math.cos(a / 10 * math.pi), y + 0.6 * s - 1.2 * s * math.sin(a / 10 * math.pi)) for a in range(11)],
              "#7d4f1c")


def _marsh(c: _Canvas, x: float, y: float, s: float) -> None:
    for dx in (-0.6, 0, 0.6):
        c.line([(x + dx * s, y + 0.6 * s), (x + dx * s, y - 0.6 * s)], "#3c6e62", max(1, s * 0.25))


def _spot(color: str) -> Callable[[_Canvas, float, float, float], None]:
    return lambda c, x, y, s: c.circle(x, y, 0.7 * s, color, INK)


def _river(c: _Canvas, x: float, y: float, s: float) -> None:
    c.line([(x + s * (i / 4 - 1.25), y + 0.35 * s * math.sin(i * math.pi / 2.5)) for i in range(11)], "#1f6fd0", max(1.5, s * 0.35))


FEATURE_SYMBOL = {0: _spot("#ffffff"), 1: _palm, 2: _marsh, 3: _spot("#26b6c9"), 4: _spot("#a9d86e"), 5: _tree, 6: _spot("#d8e04a")}


def _corners(x: float, y: float, size: float) -> list[Point]:
    """Clockwise from the top. size is the distance from the middle to a corner."""
    return [(x + size * math.sin(i * math.pi / 3), y - size * math.cos(i * math.pi / 3)) for i in range(6)]


def _neighbours(x: int, y: int) -> list[tuple[int, int]]:
    """Clockwise from the north-east, so neighbour i lies behind the edge from corner i to i + 1."""
    east, west = (x + 1, x) if y % 2 else (x, x - 1)
    return [(east, y + 1), (x + 1, y), (east, y - 1), (west, y - 1), (x - 1, y), (west, y + 1)]


def _symbols(t: Message) -> list[Callable]:
    found = [_hill] if t["is_hills"] and not t["is_mountain"] else []
    if t["feature_type"] in FEATURE_SYMBOL:
        found.append(FEATURE_SYMBOL[t["feature_type"]])
    if t.get("is_river"):
        found.append(_river)
    return found


def _small_text(t: Message) -> list[str]:
    """Resource, improvement and the rare features, such as natural wonders."""
    found = []
    if t["feature_type"] >= 0 and t["feature_type"] not in FEATURE:
        found.append(clean(t.get("feature_name", "feature")))
    if name := t.get("resource_name"):
        found.append(clean(name))
    if name := t.get("improvement_name"):
        found.append(f"[{clean(name)}]")
    return found


def draw(
    tiles_reply: Message, units_reply: Message, cities_reply: Message, foreign_reply: Message, x: int, y: int, radius: int,
    player_id: Optional[int] = None,
) -> bytes:
    """A PNG of the tiles within `radius` of (x,y), north up."""
    near = radius <= NEAR_RADIUS
    across = NEAR_HEX if near else FAR_HEX
    size = across / math.sqrt(3)
    margin = 0 if near else 24  # for the coordinates at the edges
    map_width, map_height = tiles_reply["map_width"], tiles_reply["map_height"]
    wrap = wrap_width(tiles_reply)
    known = {(t["x"], t["y"]): t for t in tiles_reply["tiles"]}
    top, bottom = min(y + radius, map_height - 1), max(y - radius, 0)
    left, right = x - radius, x + radius
    most = min(MAX_COLUMNS, wrap or MAX_COLUMNS)  # and never the same tile twice
    if right - left + 1 > most:
        left, right = x - most // 2, x - most // 2 + most - 1
    if not wrap:
        left, right = max(left, 0), min(right, map_width - 1)

    def at(column: int, row: int) -> Optional[Message]:
        return known.get((column % map_width if wrap else column, row))

    shown = [
        (column, row, t) for row in range(bottom, top + 1) for column in range(left, right + 1)
        if (t := at(column, row)) and (not near or hex_distance(x, y, column, row) <= radius)
    ]
    if shown:  # no pixels for rows and columns that hold nothing
        left, right = min(s[0] for s in shown), max(s[0] for s in shown)
        bottom, top = min(s[1] for s in shown), max(s[1] for s in shown)

    def center(column: int, row: int) -> Point:
        return margin + across * (column - left + 0.5 + (row % 2) / 2), margin + size * (1 + 1.5 * (top - row))

    c = _Canvas(round(across * (right - left + 1.5)) + 2 * margin, round(size * (1.5 * (top - bottom) + 2)) + 2 * margin)
    if player_id is None:
        player_id = units_reply.get("player_id")
    enemies = {i["player_id"] for key in ("units", "cities") for i in foreign_reply[key] if i["at_war"]}

    def color(owner: int) -> str:
        return YOURS if owner == player_id else ENEMY if owner in enemies else OTHER

    for column, row, t in shown:
        cx, cy = center(column, row)
        corners = _corners(cx, cy, size)
        c.polygon(corners, TERRAIN_COLOR.get(7 if t["is_mountain"] else t["terrain_type"], "#ff00ff"))
        if t["is_mountain"]:
            s = size * 0.55
            c.polygon([(cx, cy - s), (cx - s, cy + 0.6 * s), (cx + s, cy + 0.6 * s)], "#3d3835")
            c.polygon([(cx, cy - s), (cx - 0.35 * s, cy - 0.44 * s), (cx + 0.35 * s, cy - 0.44 * s)], "white")
        if not t["is_visible"]:
            c.polygon(corners, FOG)
        c.line([*corners, corners[0]], (0, 0, 0, 90), 1)
    for column, row, t in shown:
        cx, cy = center(column, row)
        if "route_type" in t:
            for next_column, next_row in _neighbours(column, row):
                if "route_type" in (at(next_column, next_row) or {}):
                    nx, ny = center(next_column, next_row)
                    c.line([(cx, cy), ((cx + nx) / 2, (cy + ny) / 2)], "#8a5a2b", size * 0.09)
        if "owner_id" in t:
            corners = _corners(cx, cy, size * 0.95)
            for i, place in enumerate(_neighbours(column, row)):
                if (at(*place) or {}).get("owner_id") != t["owner_id"]:
                    c.line([corners[i], corners[(i + 1) % 6]], color(t["owner_id"]), max(3, size * 0.07))

    mine = {"units": {}, "cities": {}}
    for key, reply in (("units", units_reply), ("cities", cities_reply)):
        for i in reply[key]:
            mine[key].setdefault((i["x"], i["y"]), []).append((i, YOURS))
        for i in foreign_reply[key]:
            shade = ENEMY if i["at_war"] else OTHER
            mine[key].setdefault((i["x"], i["y"]), []).append((i, shade))

    for column, row, t in shown:
        cx, cy = center(column, row)
        here = (column % map_width if wrap else column, row)
        cities, units = mine["cities"].get(here, []), mine["units"].get(here, [])
        units = sorted(units, key=lambda u: not u[0]["is_combat_unit"])
        if near:
            _near_tile(c, t, here, cities, units, cx, cy, size)
        else:
            _far_tile(c, t, cities, units, cx, cy, size)
    if not near:
        _edges(c, center, map_width if wrap else 0, left, right, bottom, top, margin)
    return c.png()


def contents(
    units_reply: Message, cities_reply: Message, others: dict[tuple[int, int], list[str]], x: int, y: int, radius: int, wrap: int,
) -> str:
    """The units and cities in the picture, with the IDs that orders need. `others` is what foreign players have."""
    here = [((i["x"], i["y"]), f"your city {clean(i['name'])} (city {i['id']})") for i in cities_reply["cities"]]
    here += [((i["x"], i["y"]), f"your {clean(i['unit_type_name'])} (unit {i['id']})") for i in units_reply["units"]]
    here += [(place, text) for place, texts in others.items() for text in texts]
    rows = sorted((d, *place, text) for place, text in here if (d := hex_distance(x, y, *place, wrap)) <= radius)
    return "\n".join(f"({column},{row}) distance {d}: {text}" for d, column, row, text in rows) or "No units or cities here."


def _name(u: Message) -> str:
    return clean(u.get("unit_type_name") or u["name"])


def _health(u: Message) -> str:
    """Nothing for a unit at full health. The DLL gives hit points for foreign units and damage for the player's own."""
    full = u["max_hit_points"]
    left = u.get("hit_points", full - u.get("damage", 0))
    return f" {max(1, round(100 * left / full))}%" if left < full else ""


def _near_tile(c: _Canvas, t: Message, here: tuple[int, int], cities: list, units: list, cx: float, cy: float, size: float) -> None:
    wide = size * 1.62
    c.text(cx, cy - 0.68 * size, f"{here[0]},{here[1]}", 13, halo=True)
    symbols = _symbols(t)
    for i, symbol in enumerate(symbols):
        symbol(c, cx + (i - (len(symbols) - 1) / 2) * size * 0.46, cy + 0.64 * size, size * 0.19)
    labels = [(clean(i["name"]), shade, 2) for i, shade in cities]
    labels += [(f"{_name(u)}{_health(u)}", shade, 8) for u, shade in units]
    if len(labels) > 3:
        labels[2:] = [(f"+{len(labels) - 2} more", labels[2][1], 8)]
    words = " ".join(_small_text(t))
    rows = len(labels) + bool(words)
    step = size * 0.35
    line = cy - step * (rows - 1) / 2 + size * 0.03
    for text, shade, round_by in labels:
        c.label(cx, line, text, 13, shade, wide, round_by)
        line += step
    if words:
        c.text(cx, line, words, 12, width=wide, halo=True)


def _far_tile(c: _Canvas, t: Message, cities: list, units: list, cx: float, cy: float, size: float) -> None:
    symbols = _symbols(t)
    low = 0.55 if cities or units or t.get("resource_name") else 0
    for i, symbol in enumerate(symbols):
        symbol(c, cx + (i - (len(symbols) - 1) / 2) * size * 0.58, cy + low * size, size * 0.24)
    if cities:
        c.box(cx, cy - 0.1 * size, size * 0.95, size * 0.8, cities[0][1], 1)
        c.text(cx, cy - 0.1 * size, clean(cities[0][0]["name"])[:3], 12, "white")
    elif units:
        c.circle(cx, cy - 0.1 * size, size * 0.42, units[0][1], "white")
        c.text(cx, cy - 0.1 * size, _name(units[0][0])[:2], 12, "white")
    elif t.get("resource_name"):
        c.text(cx, cy - 0.15 * size, clean(t["resource_name"]), 10, width=size * 1.6, halo=True)


def _edges(c: _Canvas, center, wrap: int, left: int, right: int, bottom: int, top: int, margin: int) -> None:
    width, height = (side / SMOOTH for side in c.image.size)
    for column in range(left, right + 1):
        if column % 2 == 0:
            for row, place in ((top, margin / 2), (bottom, height - margin / 2)):
                c.text(center(column, row)[0], place, str(column % wrap if wrap else column), 13, "white")
    for row in range(bottom, top + 1):
        for place in (margin / 2, width - margin / 2):
            c.text(place, center(left, row)[1], str(row), 13, "white")
