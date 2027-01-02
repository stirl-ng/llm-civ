"""Draws the map as a picture, from the DLL's replies. It never touches the game's screen.

Like the other views it shows what the player can see and states facts (D9). Everything is written out in words: a
colour or a symbol alone is easy to misread. The same facts as text are in views.map_region.
"""

from __future__ import annotations

import io
import math
from dataclasses import dataclass, field
from typing import Literal, Optional

from PIL import Image, ImageColor, ImageDraw, ImageFont

from .views import FEATURE, ROUTE, Message, clean, hex_distance, wrap_width

# Claude counts an image in patches of 28 x 28 pixels, GPT in 32 x 32, so the size is the price. Few tiles get large
# hexagons with every line of text. Many tiles get small ones, and the least important lines go (see _lines).
LARGEST_HEX, SMALLEST_HEX = 128, 56  # pixels from side to side
PATCHES = 2400  # of 28 x 28. Only a picture with the smallest hexagons may have more
MAX_WIDTH = 2000  # Claude Code and Pi shrink a picture wider than this, and that blurs the text
MAX_RADIUS = 17
MAX_COLUMNS = 35  # so many of the smallest hexagons fit the width
SMALLEST_FONT = 9
SMOOTH = 2  # drawn this much larger, then reduced, for clean edges

GROUND = {0: "grass", 1: "plains", 2: "desert", 3: "tundra", 4: "snow", 5: "coast", 6: "ocean", 7: "mountain"}
YIELD = {"food": "food", "production": "prod", "gold": "gold", "science": "sci", "culture": "cult", "faith": "faith"}
YIELD_LETTER = {"food": "F", "production": "P", "gold": "G", "science": "S", "culture": "C", "faith": "Fa"}

UNEXPLORED = "#26262b"
FOG, FOG_SHARE = "#77777d", 0.45  # how far a tile in fog goes to this grey
INK = "#111114"
YOURS, ENEMY, OTHER = "#1746b0", "#b51a1a", "#6b3290"  # labels: you, at war with you, everybody else
TERRAIN_COLOR = {
    0: "#8fbb68", 1: "#d6c278", 2: "#f0e2b4", 3: "#b3b69d", 4: "#f4f6f8", 5: "#a3d0e6", 6: "#6d9dc8", 7: "#9a928c",
}
NOBODY_LAND, NOBODY_WATER = "#f1ece0", "#cfe2ee"
YOUR_LAND, ENEMY_LAND = "#a5c3fa", "#f5a59b"
OTHER_LAND = ("#dcb7f0", "#f7cd8e", "#97dcc4", "#f3b3d3", "#c8d682", "#c9b9a4")  # one for each other owner

ColorBy = Literal["owner", "terrain"]
Point = tuple[float, float]
Texts = tuple[str, ...]  # the same thing said ever shorter


@dataclass
class Scene:
    """The replies of the DLL that a picture needs, and what follows from them."""

    tiles: Message
    units: Message
    cities: Message
    foreign: Message
    diplomacy: Message
    player_id: int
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

    def owner_name(self, t: Message) -> str:
        return clean(t["owner_name"]) if "owner_name" in t else f"player {t['owner_id']}"


@dataclass
class View:
    """What to show: the tiles within `radius` of (x,y), all that is on them or one kind of thing."""

    x: int
    y: int
    radius: int = 4
    show: str = "everything"  # or units, cities, resources, or the name of a resource
    fog: bool = True  # with the tiles that are not in sight now

    def __post_init__(self) -> None:
        self.show = self.show.strip().lower() or "everything"
        self.radius = max(0, min(self.radius, MAX_RADIUS))

    def wants(self, kind: str) -> bool:
        return self.show in ("everything", kind)

    def wants_resource(self, t: Message) -> bool:
        name = clean(t.get("resource_name", "")).lower()
        return bool(name) and (self.wants("resources") or self.show == name)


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


def caption(scene: Scene, view: View, others: dict[tuple[int, int], list[str]]) -> str:
    """Whose land it is, and the units, cities and resources in the picture, with the IDs that orders need.

    `others` is what foreign players have on each tile.
    """
    shown = tiles_of(scene, view)
    places = {(t["x"], t["y"]): hex_distance(view.x, view.y, column, row) for column, row, t in shown}
    lines = [f"Tiles within {view.radius} of ({view.x},{view.y})" + ("." if view.fog else ", only those in sight now.")]
    owners = {t["owner_id"]: scene.owner_name(t) for _, _, t in shown if "owner_id" in t and t["owner_id"] != scene.player_id}
    lines += [f"Land of {name} (player {owner}): {ACCESS[scene.access(owner)]}." for owner, name in sorted(owners.items())]

    here: list[tuple[tuple[int, int], str]] = []
    if view.wants("cities"):
        here += [((i["x"], i["y"]), f"your city {clean(i['name'])} (city {i['id']}), size {i['population']}")
                 for i in scene.cities["cities"]]
    if view.wants("units"):
        here += [((i["x"], i["y"]), f"your {clean(i['unit_type_name'])} (unit {i['id']}), level {i['level']}")
                 for i in scene.units["units"]]
    for place, texts in others.items():
        cities = sum(1 for i in scene.foreign["cities"] if (i["x"], i["y"]) == place)  # they come first
        here += [(place, text) for text in texts[:cities] if view.wants("cities")]
        here += [(place, text) for text in texts[cities:] if view.wants("units")]
    if view.show != "everything":
        for _, _, t in shown:
            if view.wants_resource(t):
                owner = scene.owner_name(t) if "owner_id" in t else "nobody"
                here.append(((t["x"], t["y"]), f"{_resource(t)}, land of {owner}" + ("" if t["is_visible"] else ", in fog")))
    rows = sorted((places[place], *place, text) for place, text in here if place in places)
    lines += [f"({column},{row}) distance {distance}: {text}" for distance, column, row, text in rows]
    if not rows:
        lines.append(f"Nothing here for show={view.show}." if view.show != "everything" else "No units or cities here.")
        names = sorted({clean(t["resource_name"]) for _, _, t in shown if "resource_name" in t})
        if view.show not in ("everything", "units", "cities") and names:
            lines.append(f"Resources here: {', '.join(names)}.")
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

    def text(self, x: float, y: float, texts: tuple[str, ...], size: float, width: float, label: Optional[str] = None) -> None:
        """Dark text, or white text on a label of this colour. `texts` says the same ever shorter: the first that fits."""
        text, size = self._fitting(texts, size, (width - (8 if label else 0)) * SMOOTH)
        font = ImageFont.load_default(size * SMOOTH)
        x, y = x * SMOOTH, y * SMOOTH
        if label:
            half, high = font.getlength(text) / 2 + 4 * SMOOTH, size * 0.62 * SMOOTH
            self.draw.rounded_rectangle([x - half, y - high, x + half, y + high], 3 * SMOOTH, fill=label)
        self.draw.text((x, y), text, font=font, fill="white" if label else INK, anchor="mm")

    def _fitting(self, texts: tuple[str, ...], size: float, room: float) -> tuple[str, float]:
        for text in texts:
            for smaller in (size, (size + SMALLEST_FONT) / 2, SMALLEST_FONT):
                if ImageFont.load_default(smaller * SMOOTH).getlength(text) <= room:
                    return text, smaller
        font = ImageFont.load_default(SMALLEST_FONT * SMOOTH)
        while len(text) > 3 and font.getlength(text + "..") > room:
            text = text[:-1].rstrip()
        return text + "..", SMALLEST_FONT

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


def _hex_size(columns: int, rows: int) -> int:
    for across in range(LARGEST_HEX, SMALLEST_HEX, -1):
        width, height = _picture_size(columns, rows, across)
        if width <= MAX_WIDTH and height <= MAX_WIDTH and math.ceil(width / 28) * math.ceil(height / 28) <= PATCHES:
            return across
    return SMALLEST_HEX


def draw(scene: Scene, view: View, color_by: ColorBy = "owner") -> bytes:
    """A PNG, north up."""
    shown = tiles_of(scene, view)
    if not shown:
        return _Canvas(56, 56).png()
    left, right = min(s[0] for s in shown), max(s[0] for s in shown)
    bottom, top = min(s[1] for s in shown), max(s[1] for s in shown)
    across = _hex_size(right - left + 1, top - bottom + 1)
    size = across / math.sqrt(3)
    c = _Canvas(*_picture_size(right - left + 1, top - bottom + 1, across))

    def center(column: int, row: int) -> Point:
        return across * (column - left + 0.5 + (row % 2) / 2), size * (1 + 1.5 * (top - row))

    owners = sorted({t["owner_id"] for t in scene.known.values() if "owner_id" in t and t["owner_id"] != scene.player_id})
    for column, row, t in shown:
        corners = _corners(*center(column, row), size)
        fill = TERRAIN_COLOR.get(7 if t["is_mountain"] else t["terrain_type"], "#ff00ff")
        if color_by == "owner":
            fill = _land(scene, t, owners)
        if not t["is_visible"]:
            fill = _mix(fill, FOG, FOG_SHARE)
        c.polygon(corners, fill)
        c.line([*corners, corners[0]], "#5b5b60", 1)
    for column, row, t in shown:
        if "owner_id" in t:
            corners = _corners(*center(column, row), size * 0.96)
            access = scene.access(t["owner_id"])
            shade = YOURS if access == "yours" else ENEMY if access == "at war" else OTHER
            for i, (nx, ny) in enumerate(_neighbours(column, row)):
                beyond = scene.known.get((nx % scene.wrap if scene.wrap else nx, ny), {})
                if beyond.get("owner_id") != t["owner_id"]:
                    c.line([corners[i], corners[(i + 1) % 6]], shade, max(2, size * 0.05))

    there = _things(scene)
    font = max(9.5, min(12.5, across * 0.1))
    step = font * 1.24
    for column, row, t in shown:
        cx, cy = center(column, row)
        lines = _lines(scene, view, t, there.get((t["x"], t["y"]), []), int(1.56 * size / step))
        for i, (texts, label) in enumerate(lines):
            down = step * (i - (len(lines) - 1) / 2)
            # A hexagon is as wide as `across` in its middle half, and narrows to a point above and below.
            beside = max(0.0, abs(down) + font * 0.35 - size / 2)
            c.text(cx, cy + down, texts, font, across - 6 - 2 * math.sqrt(3) * beside, label)
    return c.png()


def _mix(a: str, b: str, share: float) -> tuple[int, ...]:
    return tuple(round(p * (1 - share) + q * share) for p, q in zip(ImageColor.getrgb(a), ImageColor.getrgb(b)))


def _land(scene: Scene, t: Message, owners: list[int]) -> str:
    if "owner_id" not in t:
        return NOBODY_WATER if t["is_water"] else NOBODY_LAND
    access = scene.access(t["owner_id"])
    if access in ("yours", "at war"):
        return YOUR_LAND if access == "yours" else ENEMY_LAND
    return OTHER_LAND[owners.index(t["owner_id"]) % len(OTHER_LAND)]


def _things(scene: Scene) -> dict[tuple[int, int], list[tuple[str, Texts, str]]]:
    """Cities and units on each tile: (kind, texts, colour of the label), cities first, then fighting units."""
    there: dict[tuple[int, int], list[tuple[str, Texts, str]]] = {}

    def add(kind: str, i: Message, texts: Texts, shade: str) -> None:
        there.setdefault((i["x"], i["y"]), []).append((kind, texts, shade))

    def city(i: Message, shade: str) -> None:
        name, size = clean(i["name"]), i.get("population")  # no size for a foreign city in fog
        add("cities", i, (f"{name} size {size}", f"{name} {size}", f"{name[:8].rstrip()}.. {size}") if size else (name,), shade)

    for i in scene.cities["cities"]:
        city(i, YOURS)
    for i in scene.foreign["cities"]:
        city(i, ENEMY if i["at_war"] else OTHER)
    for i in sorted(scene.units["units"], key=lambda u: not u["is_combat_unit"]):
        add("units", i, (clean(i["unit_type_name"]) + (f" L{i['level']}" if i["is_combat_unit"] else "") + _health(i),), YOURS)
    for i in sorted(scene.foreign["units"], key=lambda u: not u["is_combat_unit"]):
        whose, name = "enemy" if i["at_war"] else clean(i["owner_name"]).removeprefix("The "), clean(i["name"]) + _health(i)
        add("units", i, (f"{whose} {name}", name), ENEMY if i["at_war"] else OTHER)
    return there


def _lines(
    scene: Scene, view: View, t: Message, there: list[tuple[str, Texts, str]], most: int
) -> list[tuple[Texts, Optional[str]]]:
    """(texts, colour of its label) from top to bottom, without the least important ones if there is no room."""
    lines = [(0, (f"{t['x']},{t['y']}" + ("" if t["is_visible"] else " fog"),), None)]  # the number: 0 stays longest
    things = [(texts, shade) for kind, texts, shade in there if view.wants(kind)]
    room = max(1, most - 2)
    if len(things) > room:
        last, shade = things[room - 1]
        things[room - 1:] = [(tuple(f"{text} +{len(things) - room}" for text in last), shade)]
    lines += [(1, texts, shade) for texts, shade in things]
    resource = view.wants_resource(t)
    everything = view.show == "everything"
    if "owner_id" in t and (everything or things or resource):
        access, name = scene.access(t["owner_id"]), scene.owner_name(t).removeprefix("The ")
        lines.append((2, ("yours",) if access == "yours" else (f"{name}: {access}", name), None))
    if everything:
        lines.append((4, (_ground(t),), None))
        if along := [w for w in ("river" if t.get("is_river") else "", ROUTE.get(t.get("route_type", -1), "")) if w]:
            lines.append((6, (", ".join(along),), None))
    worked = f"[{clean(t['improvement_name'])}]" if "improvement_name" in t and (everything or resource) else ""
    if resource:
        lines.append((3, (f"{_resource(t)} {worked}".strip(), _resource(t)), None if everything else INK))
    elif worked:
        lines.append((3, (worked,), None))
    if everything and (found := t.get("yields")):
        words = " ".join(f"{n} {YIELD.get(name, name)}" for name, n in found.items())
        lines.append((5, (words, " ".join(f"{n}{YIELD_LETTER.get(name, name)}" for name, n in found.items())), None))
    while len(lines) > max(1, most):
        lines.remove(max(lines, key=lambda line: line[0]))
    return [(texts, label) for _, texts, label in lines]


def _ground(t: Message) -> str:
    if t["is_mountain"]:
        return "mountain"
    words = [GROUND.get(t["terrain_type"], "")] + (["hills"] if t["is_hills"] else [])
    if t["feature_type"] >= 0:
        words.append((FEATURE.get(t["feature_type"]) or clean(t.get("feature_name", ""))).lower())
    return " ".join(words)


def _resource(t: Message) -> str:
    count = t.get("resource_quantity", 1)
    return (f"{count} " if count > 1 else "") + clean(t["resource_name"])


def _health(u: Message) -> str:
    """Nothing for a unit at full health. The DLL gives hit points for foreign units and damage for the player's own."""
    full = u["max_hit_points"]
    left = u.get("hit_points", full - u.get("damage", 0))
    return f" {max(1, round(100 * left / full))}%" if left < full else ""
