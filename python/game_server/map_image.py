"""Draws the map as a picture, from the DLL's replies. It never touches the game's screen.

Like the other views it shows what the player can see and states facts (D9). Each tile is written out as YAML-like
"key: value" lines: a colour or a symbol alone is easy to misread. The same facts as text are in views.map_region.
"""

from __future__ import annotations

import io
import math
from dataclasses import dataclass, field, replace
from functools import lru_cache
from typing import Literal, Optional, get_args

from PIL import Image, ImageColor, ImageDraw, ImageFont

from .screens import foreign_city
from .views import FEATURE, ROUTE, Message, clean, hex_distance, moves, wrap_width

# Claude counts an image in patches of 28 x 28 pixels, GPT in 32 x 32, so the size is the price. The hexagons are as
# small as the writing on them allows. When there is too much for PATCHES, tiles lose lines and say so with "...".
LARGEST_HEX, SMALLEST_HEX = 200, 56  # pixels from side to side
PATCHES = 3000  # of 28 x 28. Only a picture with the smallest hexagons may have more
MAX_WIDTH = 2000  # Claude Code and Pi shrink a picture wider than this, and that blurs the text
MAX_RADIUS = 17
MAX_COLUMNS = 35  # so many of the smallest hexagons fit the width
FONTS = (12, 10.5, 9)  # the largest that leaves room for everything
HEADING = 1.6  # the coordinate, next to the other lines
LINE = 1.24  # from one line to the next, in font sizes
SMOOTH = 2  # drawn this much larger, then reduced, for clean edges

# What a tile can say, the most important first. The coordinate and the fog are always there.
Field = Literal["owner", "unit", "city", "resource", "improvement", "terrain", "yields", "unit_stats"]
FIELDS: tuple[Field, ...] = get_args(Field)
CLOSE_FIELDS: tuple[Field, ...] = ("owner", "unit", "city", "improvement", "terrain")  # what a person sees at a glance
WIDE_FIELDS: tuple[Field, ...] = ("owner", "unit", "city")  # with the coordinate, all that stays readable on many tiles
WIDE = 5  # the radius from which the second is the default

GROUND = {0: "grass", 1: "plains", 2: "desert", 3: "tundra", 4: "snow", 5: "coast", 6: "ocean", 7: "mountain"}
YIELD_LETTER = {"food": "F", "production": "P", "gold": "G", "science": "S", "culture": "C", "faith": "Fa"}

# The DLL names a civilization, as in "Russia" and "The Aztecs", but does not give the adjective.
ADJECTIVE = {
    "America": "American", "Arabia": "Arabian", "Assyria": "Assyrian", "Austria": "Austrian", "Aztecs": "Aztec",
    "Babylon": "Babylonian", "Barbarians": "Barbarian", "Brazil": "Brazilian", "Byzantium": "Byzantine",
    "Carthage": "Carthaginian", "Celts": "Celtic", "China": "Chinese", "Denmark": "Danish", "Egypt": "Egyptian",
    "England": "English", "Ethiopia": "Ethiopian", "France": "French", "Germany": "German", "Greece": "Greek",
    "Huns": "Hunnic", "Inca": "Incan", "India": "Indian", "Indonesia": "Indonesian", "Iroquois": "Iroquois",
    "Japan": "Japanese", "Korea": "Korean", "Maya": "Mayan", "Mongolia": "Mongolian", "Morocco": "Moroccan",
    "Netherlands": "Dutch", "Ottomans": "Ottoman", "Persia": "Persian", "Poland": "Polish", "Polynesia": "Polynesian",
    "Portugal": "Portuguese", "Rome": "Roman", "Russia": "Russian", "Siam": "Siamese", "Spain": "Spanish",
    "Sweden": "Swedish", "Venice": "Venetian", "Zulus": "Zulu",
}

UNEXPLORED = "#26262b"
FOG, FOG_SHARE = "#77777d", 0.45  # how far a tile in fog goes to this grey
INK = "#111114"
YOURS, ENEMY, OTHER = "#1746b0", "#b51a1a", "#6b3290"  # labels: you, at war with you, everybody else
TERRAIN_COLOR = {
    0: "#8fbb68", 1: "#d6c278", 2: "#f0e2b4", 3: "#b3b69d", 4: "#f4f6f8", 5: "#a3d0e6", 6: "#6d9dc8", 7: "#9a928c",
}
NOBODY_LAND, NOBODY_WATER = "#f1ece0", "#cfe2ee"
YOUR_LAND, ENEMY_LAND = "#a5c3fa", "#f5a59b"
OTHER_LAND = "#d9b8ee"
# One for each other owner, resource or improvement. They repeat when there are more, and the name is on the tile.
COLORS = ("#dcb7f0", "#f7cd8e", "#97dcc4", "#f3b3d3", "#c8d682", "#e0a98a", "#9fc9d9", "#e6e07a", "#b7b3e6", "#a9d79a")
POOR, RICH = "#f6f1df", "#5fae4e"  # yields, from nothing to RICH_YIELDS in all
RICH_YIELDS = 8

Point = tuple[float, float]
Texts = tuple[str, ...]  # the same thing said ever shorter


@dataclass(frozen=True)
class Line:
    field: str
    texts: Texts
    label: Optional[str] = None  # the colour behind it
    scale: float = 1  # the size of the text, next to an ordinary line


@dataclass
class Scene:
    """The replies of the DLL that a picture needs, and what follows from them."""

    tiles: Message
    units: Message
    cities: Message
    foreign: Message
    diplomacy: Message
    player_id: int
    empire: str = ""  # as game_start has it: "Russian Empire"
    wrap: int = field(init=False)
    known: dict[tuple[int, int], Message] = field(init=False)

    def __post_init__(self) -> None:
        self.wrap = wrap_width(self.tiles)
        self.known = {(t["x"], t["y"]): t for t in self.tiles["tiles"]}

    def access(self, owner: int) -> str:
        """What the borders of this player mean for a unit of yours."""
        if owner == self.player_id:
            return "yours"
        for c in self.diplomacy["civilizations"]:
            if c["player_id"] == owner:
                return "at war" if c["at_war"] else "open" if c["their_borders_open_to_you"] else "closed"
        for s in self.diplomacy["city_states"]:
            if s["player_id"] == owner:
                return "at war" if s["at_war"] else "open" if s["is_friend"] or s["is_ally"] else "trespass"
        return "not met"

    def you(self) -> str:
        """The adjective of the player's own civilization."""
        name = next((t["owner_name"] for t in self.known.values() if t.get("owner_id") == self.player_id and "owner_name" in t), "")
        return adjective(name) if name else clean(self.empire).removesuffix(" Empire") or "Your"

    def owner_name(self, t: Message) -> str:
        return clean(t["owner_name"]) if "owner_name" in t else f"player {t['owner_id']}"


def adjective(name: str) -> str:
    """"Roman" for Rome. A city-state, or a civilization of another mod, keeps its name."""
    short = clean(name).removeprefix("The ")
    return ADJECTIVE.get(short, short)


@dataclass
class View:
    """What to show: the tiles within `radius` of (x,y), and what to say about them."""

    x: int
    y: int
    radius: int = 3
    fields: tuple[Field, ...] = ()  # none means the default for this radius
    color_by: Field = "terrain"
    find: str = ""  # only tiles with this in a field are written out, and that field too
    fog: bool = True  # with the tiles that are not in sight now

    def __post_init__(self) -> None:
        self.find = self.find.strip().lower()
        self.radius = max(0, min(self.radius, MAX_RADIUS))
        self.fields = self.fields or (CLOSE_FIELDS if self.radius < WIDE else WIDE_FIELDS)


def tiles_of(scene: Scene, view: View) -> list[tuple[int, int, Message]]:
    """(column, row, tile). A column can lie past the edge of a map that wraps around."""
    left, right = view.x - view.radius, view.x + view.radius
    most = min(MAX_COLUMNS, scene.wrap or MAX_COLUMNS)  # and never the same tile twice
    if right - left + 1 > most:
        left, right = view.x - most // 2, view.x - most // 2 + most - 1
    found = []
    for row in range(view.y - view.radius, view.y + view.radius + 1):
        for column in range(left, right + 1):
            t = scene.known.get((column % scene.wrap if scene.wrap else column, row))
            if t and (view.fog or t["is_visible"]) and hex_distance(view.x, view.y, column, row) <= view.radius:
                found.append((column, row, t))
    return found


# --- The text that comes with the picture ----------------------------------------


ACCESS = {
    "open": "your units may enter",
    "closed": "closed borders, your units cannot enter without open borders or war",
    "trespass": "your units can enter, but that is trespassing and costs influence, unless you are friends",
    "at war": "at war with you",
    "not met": "you have not met them",
}


def caption(scene: Scene, view: View, left_out: list[str]) -> str:
    """Whose land it is, and the units and cities in the picture, with the IDs that orders need.

    `left_out` has the fields that draw had no room for.
    """
    there = _things(scene)
    shown = [(hex_distance(view.x, view.y, column, row), t) for column, row, t in tiles_of(scene, view)]
    lines = [f"Tiles within {view.radius} of ({view.x},{view.y})" + ("." if view.fog else ", only those in sight now.")
             + f" The {scene.you()} units, cities and land are yours."]
    if left_out:
        lines.append(
            f'Some tiles had no room for: {", ".join(left_out)}. They show "...". Fewer fields or a smaller radius make room.')
    if "owner" in view.fields:
        owners = {t["owner_id"]: scene.owner_name(t) for _, t in shown if "owner_id" in t and t["owner_id"] != scene.player_id}
        lines += [f"Land of {name} (player {owner}): {ACCESS[scene.access(owner)]}." for owner, name in sorted(owners.items())]

    written = {(t["x"], t["y"]): distance for distance, t in shown if _found(view, _all_lines(scene, t, there))}
    here: list[tuple[tuple[int, int], str]] = []
    if "city" in view.fields:
        here += [((i["x"], i["y"]), f"{scene.you()} city {clean(i['name'])} (city {i['id']}), size {i['population']}")
                 for i in scene.cities["cities"]]
        here += [((i["x"], i["y"]), foreign_city(i)) for i in scene.foreign["cities"]]
    if "unit" in view.fields:
        stats = "unit_stats" in view.fields
        here += [((i["x"], i["y"]), f"{scene.you()} {clean(i['unit_type_name'])} (unit {i['id']})"
                  + (f", {_own_stats(i)}" if stats else "")) for i in scene.units["units"]]
        here += [((i["x"], i["y"]), f"{adjective(i['owner_name'])} {clean(i['name'])} (player {i['player_id']})"
                  + (", at war with you" if i["at_war"] else "") + (", embarked" if i.get("is_embarked") else "")
                  + (f", {_foreign_stats(i)}" if stats else "")) for i in scene.foreign["units"]]
    if view.find:
        for _, t in shown:
            if (t["x"], t["y"]) in written:
                about = [line.texts[0] for line in _lines(scene, view, t, there) if line.field in FIELDS and line.field not in ("unit", "unit_stats", "city")]
                here += [((t["x"], t["y"]), ", ".join(about))] if about else []
    rows = sorted((written[place], *place, text) for place, text in here if place in written)
    lines += [f"({column},{row}) distance {distance}: {text}" for distance, column, row, text in rows]
    if view.find and not written:
        lines.append(f'No tile here has "{view.find}" in a field.')
        if names := sorted({clean(t["resource_name"]) for _, t in shown if "resource_name" in t}):
            lines.append(f"Resources here: {', '.join(names)}.")
    elif not rows and {"unit", "city"} & set(view.fields):
        lines.append("No units or cities here.")
    return "\n".join(lines)


# --- The picture ----------------------------------------------------------------


class _Canvas:
    def __init__(self, width: int, height: int):
        self.image = Image.new("RGB", (width * SMOOTH, height * SMOOTH), UNEXPLORED)
        self.draw = ImageDraw.Draw(self.image)

    def polygon(self, points: list[Point], fill) -> None:
        self.draw.polygon([(x * SMOOTH, y * SMOOTH) for x, y in points], fill=fill)

    def line(self, points: list[Point], fill, width: float) -> None:
        self.draw.line([(x * SMOOTH, y * SMOOTH) for x, y in points], fill=fill, width=round(width * SMOOTH), joint="curve")

    def text(self, x: float, y: float, text: str, size: float, label: Optional[str] = None, bold: bool = False) -> None:
        """Dark text, or white text on a label of this colour."""
        x, y = x * SMOOTH, y * SMOOTH
        if label:
            half, high = (_length(text) * size / 2 + 3) * SMOOTH, size * 0.62 * SMOOTH
            self.draw.rounded_rectangle([x - half, y - high, x + half, y + high], 3 * SMOOTH, fill=label)
        self.draw.text((x, y), text, font=ImageFont.load_default(size * SMOOTH), fill="white" if label else INK, anchor="mm",
                       stroke_width=size * SMOOTH * 0.03 if bold else 0)

    def png(self) -> bytes:
        width, height = self.image.size
        small = self.image.resize((width // SMOOTH, height // SMOOTH), Image.Resampling.LANCZOS)
        out = io.BytesIO()
        # A harness sends every picture again with every request, so the file is small too.
        small.quantize(255, kmeans=1).save(out, "PNG", optimize=True)
        return out.getvalue()


def _corners(x: float, y: float, size: float) -> list[Point]:
    """Clockwise from the top. size is the distance from the middle to a corner."""
    return [(x + size * math.sin(i * math.pi / 3), y - size * math.cos(i * math.pi / 3)) for i in range(6)]


def _neighbours(x: int, y: int) -> list[tuple[int, int]]:
    """Clockwise from the north-east, so neighbour i lies behind the edge from corner i to i + 1."""
    east, west = (x + 1, x) if y % 2 else (x, x - 1)
    return [(east, y + 1), (x + 1, y), (east, y - 1), (west, y - 1), (x - 1, y), (west, y + 1)]


def _picture_size(columns: int, rows: int, across: float) -> tuple[int, int]:
    return round(across * (columns + 0.5)), round(across / math.sqrt(3) * (1.5 * (rows - 1) + 2))


@lru_cache(4096)
def _length(text: str) -> float:
    """How long the text is, in font sizes."""
    return ImageFont.load_default(100).getlength(text) / 100


def _rooms(lines: list[Line], font: float, across: float) -> list[tuple[float, float]]:
    """(how far below the middle, how wide) for each of the lines in a hexagon."""
    size = across / math.sqrt(3)
    downs, top = [], -sum(line.scale for line in lines) / 2
    for line in lines:
        downs.append(font * LINE * (top + line.scale / 2))
        top += line.scale
    # A hexagon is as wide as `across` in its middle half, and narrows to a point above and below.
    return [(down, across - 8 - 2 * math.sqrt(3) * max(0.0, abs(down) + font * line.scale * 0.4 - size / 2))
            for line, down in zip(lines, downs)]


SHORTEST = 3  # the last of the texts of a line. A line with fewer texts stays at its own last


def _fits(lines: list[Line], font: float, across: float, short: int) -> bool:
    rooms = _rooms(lines, font, across)
    return all(_length(line.texts[min(short, len(line.texts) - 1)]) * font * line.scale + (6 if line.label else 0) <= width
               for line, (_, width) in zip(lines, rooms))


def _layout(columns: int, rows: int, tiles: list[list[Line]]) -> tuple[int, float]:
    """(pixels across a hexagon, font size): the largest writing with room for everything, on the smallest hexagons."""
    def affordable(across: int) -> bool:
        width, height = _picture_size(columns, rows, across)
        return width <= MAX_WIDTH and height <= MAX_WIDTH and math.ceil(width / 28) * math.ceil(height / 28) <= PATCHES

    largest = next((a for a in range(LARGEST_HEX, SMALLEST_HEX, -2) if affordable(a)), SMALLEST_HEX)
    for short in range(SHORTEST + 1):
        for font in FONTS:
            if all(_fits(lines, font, largest, short) for lines in tiles):
                return next(a for a in range(SMALLEST_HEX, largest + 1, 2)
                            if all(_fits(lines, font, a, short) for lines in tiles)), font
    return largest, FONTS[-1]


def draw(scene: Scene, view: View) -> tuple[bytes, list[str]]:
    """A PNG, north up, and the fields that some tiles had no room for."""
    shown = tiles_of(scene, view)
    if not shown:
        return _Canvas(56, 56).png(), []
    there = _things(scene)
    written = [_lines(scene, view, t, there) for _, _, t in shown]
    left, right = min(s[0] for s in shown), max(s[0] for s in shown)
    bottom, top = min(s[1] for s in shown), max(s[1] for s in shown)
    across, font = _layout(right - left + 1, top - bottom + 1, written)
    if any(_squeeze(lines, font, across)[1] for lines in written):  # no heading, so that fewer lines have to go
        written = [[replace(line, scale=1) for line in lines] for lines in written]
    size = across / math.sqrt(3)
    c = _Canvas(*_picture_size(right - left + 1, top - bottom + 1, across))

    def center(column: int, row: int) -> Point:
        return across * (column - left + 0.5 + (row % 2) / 2), size * (1 + 1.5 * (top - row))

    fill = _filler(scene, view.color_by)
    for column, row, t in shown:
        corners = _corners(*center(column, row), size)
        c.polygon(corners, fill(t) if t["is_visible"] else _mix(fill(t), FOG, FOG_SHARE))
        c.line([*corners, corners[0]], "#5b5b60", 1)
    for column, row, t in shown:
        if "owner_id" in t and "owner" in view.fields:
            corners = _corners(*center(column, row), size * 0.97)
            access = scene.access(t["owner_id"])
            shade = YOURS if access == "yours" else ENEMY if access == "at war" else OTHER
            for i, (nx, ny) in enumerate(_neighbours(column, row)):
                beyond = scene.known.get((nx % scene.wrap if scene.wrap else nx, ny), {})
                if beyond.get("owner_id") != t["owner_id"]:
                    c.line([corners[i], corners[(i + 1) % 6]], shade, max(3, size * 0.05))

    left_out: set[str] = set()
    for (column, row, _), lines in zip(shown, written):
        cx, cy = center(column, row)
        kept, dropped = _squeeze(lines, font, across)
        left_out |= dropped
        for line, (down, width) in zip(kept, _rooms(kept, font, across)):
            high = font * line.scale
            room = (width - (6 if line.label else 0)) / high
            text = next((text for text in line.texts if _length(text) <= room), line.texts[-1])
            c.text(cx, cy + down, text, high, line.label, bold=line.field == "coordinate")
    return c.png(), [name for name in FIELDS if name in left_out]


def _squeeze(lines: list[Line], font: float, across: float) -> tuple[list[Line], set[str]]:
    """The lines that fit a hexagon, with "..." for the others, and the fields of those."""
    kept, dropped = list(lines), set()
    while len(kept) > 1 and not _fits(kept + ([MORE] if dropped else []), font, across, SHORTEST):
        least = max((line for line in kept[1:]), key=lambda line: FIELDS.index(line.field) if line.field in FIELDS else -1)
        kept.remove(least)
        dropped.add(least.field)
    return kept + ([MORE] if dropped else []), dropped


MORE = Line("more", ("...",))


def _mix(a: str, b: str, share: float) -> tuple[int, ...]:
    return tuple(round(p * (1 - share) + q * share) for p, q in zip(ImageColor.getrgb(a), ImageColor.getrgb(b)))


def _filler(scene: Scene, by: Field):
    """A function that gives a tile its colour."""
    def color_of(names: set) -> dict:
        return {name: COLORS[i % len(COLORS)] for i, name in enumerate(sorted(names))}

    def nothing(t: Message) -> str:
        return NOBODY_WATER if t["is_water"] else NOBODY_LAND

    if by == "terrain":
        return lambda t: TERRAIN_COLOR.get(7 if t["is_mountain"] else t["terrain_type"], NOBODY_LAND)
    if by == "yields":
        return lambda t: _mix(POOR, RICH, min(1, sum(t.get("yields", {}).values()) / RICH_YIELDS))
    if by == "owner":
        others = color_of({t["owner_id"] for t in scene.known.values() if "owner_id" in t} - {scene.player_id})
        sides = {"yours": YOUR_LAND, "at war": ENEMY_LAND}
        return lambda t: sides.get(scene.access(t["owner_id"]), others.get(t["owner_id"])) if "owner_id" in t else nothing(t)
    if by in ("resource", "improvement"):
        key = f"{by}_name"
        names = color_of({t[key] for t in scene.known.values() if key in t})
        return lambda t: names[t[key]] if key in t else nothing(t)
    sides = {YOURS: YOUR_LAND, ENEMY: ENEMY_LAND, OTHER: OTHER_LAND}
    first = {place: next((sides[line.label] for line in lines if line.field == by), None) for place, lines in _things(scene).items()}
    return lambda t: first.get((t["x"], t["y"])) or nothing(t)


def _things(scene: Scene) -> dict[tuple[int, int], list[Line]]:
    """Cities and units on each tile, cities first, then fighting units."""
    there: dict[tuple[int, int], list[Line]] = {}

    def add(field: Field, i: Message, shade: str, *texts: str) -> None:
        there.setdefault((i["x"], i["y"]), []).append(Line(field, texts, shade))

    def city(i: Message, shade: str) -> None:
        name, size = clean(i["name"]), i.get("population")  # no size for a foreign city in fog
        add("city", i, shade, *([f"city: {name}, size {size}", f"city: {name} {size}", f"{name} {size}"] if size else
                                [f"city: {name}", f"city: {name}", name]))

    def unit(i: Message, shade: str, whose: str, name: str, stats: str) -> None:
        name = clean(name)
        add("unit", i, shade, f"unit: {whose} {name}", f"{whose} {name}", name)
        add("unit_stats", i, shade, stats)

    def shade_of(i: Message) -> str:
        return ENEMY if i["at_war"] else OTHER

    def fighters_first(units: list[Message]) -> list[Message]:
        return sorted(units, key=lambda u: not u["is_combat_unit"])

    for i in scene.cities["cities"]:
        city(i, YOURS)
    for i in scene.foreign["cities"]:
        city(i, shade_of(i))
    for i in fighters_first(scene.units["units"]):
        unit(i, YOURS, scene.you(), i["unit_type_name"], _own_stats(i))
    for i in fighters_first(scene.foreign["units"]):
        unit(i, shade_of(i), adjective(i["owner_name"]), i["name"], _foreign_stats(i))
    return there


def _has(view: View, line: Line) -> bool:
    return bool(view.find) and view.find in line.texts[0].split(": ", 1)[-1].lower()


def _found(view: View, lines: list[Line]) -> bool:
    return not view.find or any(_has(view, line) for line in lines)


def _lines(scene: Scene, view: View, t: Message, there: dict[tuple[int, int], list[Line]]) -> list[Line]:
    """What the tile says, from top to bottom. The first line is its coordinate."""
    at = f"{t['x']},{t['y']}"
    first = [Line("coordinate", (at,), scale=HEADING)] + ([] if t["is_visible"] else [Line("fog", ("fog: yes",) * 3 + ("fog",))])
    lines = _all_lines(scene, t, there)
    if view.find:  # what was looked for stands out
        lines = [replace(line, label=line.label or INK) if _has(view, line) else line for line in lines]
    return first + [line for line in lines if _found(view, lines) and (line.field in view.fields or _has(view, line))]


def _all_lines(scene: Scene, t: Message, there: dict[tuple[int, int], list[Line]]) -> list[Line]:
    lines = []
    if "owner_id" in t:
        access, name = scene.access(t["owner_id"]), scene.owner_name(t)
        lines.append(Line("owner", (f"owner: {name}",) * 3 + (name,)))
        if access != "yours":
            lines.append(Line("owner", (f"entry: {access}",) * 3 + (access,)))
    lines += there.get((t["x"], t["y"]), [])
    if "resource_name" in t:
        lines.append(Line("resource", (f"resource: {_resource(t)}",)))
    if "improvement_name" in t:
        lines.append(Line("improvement", (f"improvement: {clean(t['improvement_name'])}",)))
    if "route_type" in t:
        lines.append(Line("improvement", (f"route: {ROUTE.get(t['route_type'], 'yes')}",)))
    if t["is_mountain"]:
        lines.append(Line("terrain", ("terrain: mountain",)))
    else:
        lines.append(Line("terrain", (f"terrain: {GROUND.get(t['terrain_type'], '?')}{' hills' if t['is_hills'] else ''}",)))
    if t["feature_type"] >= 0:
        name = FEATURE.get(t["feature_type"]) or clean(t.get("feature_name", "?"))
        lines.append(Line("terrain", (f"feature: {name.lower()}",)))
    if t.get("is_river"):
        lines.append(Line("terrain", ("river: yes",)))
    if found := t.get("yields"):
        lines.append(Line("yields", ("yields: " + " ".join(f"{n}{YIELD_LETTER.get(name, name)}" for name, n in found.items()),)))
    return lines


def _resource(t: Message) -> str:
    count = t.get("resource_quantity", 1)
    return (f"{count} " if count > 1 else "") + clean(t["resource_name"])


def _own_stats(u: Message) -> str:
    """HP of 100, for nearly all units. The level only for units that fight, as civilians have none to gain."""
    stats = f"HP {u['max_hit_points'] - u.get('damage', 0)}, moves {moves(u['moves_remaining'])}/{moves(u['max_moves'])}"
    if u["is_combat_unit"]:
        stats += f", level {u['level']}"
    return stats + (", can be promoted" if u.get("promotion_ready") else "")


def _foreign_stats(u: Message) -> str:
    """What a person sees when they point at the unit."""
    stats = f"HP {u['hit_points']}"
    if u["is_combat_unit"]:
        stats += f", strength {u['strength']}" + (f", ranged {u['ranged_strength']}" if u["ranged_strength"] else "")
    return stats
